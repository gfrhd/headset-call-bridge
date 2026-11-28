"""State machine connecting a HID telephony device with a softphone backend."""

from __future__ import annotations

import logging
import signal

import dbus
import dbus.mainloop.glib
from gi.repository import GLib

from .device import TelephonyDevice, pick_device
from .softphone.teams import TeamsSoftphone

log = logging.getLogger("bridge")

RECONNECT_SECONDS = 5
RING_GAP_GRACE_MS = 3000     # Teams briefly reports neither incoming nor inCall after answering
MUTE_FOLLOW_STABLE_MS = 1500  # softphone mic state must be stable this long before we mirror it
MUTE_ECHO_IGNORE_MS = 2500    # ignore softphone mic reports right after we toggled
ANSWER_TIMEOUT_MS = 5000      # after AcceptAudio, wait this long for inCall before retrying
HANGUP_TIMEOUT_MS = 5000      # after LeaveCall, ignore lingering inCall=true this long
IDLE_TOGGLE_MIN_MS = 1500     # a new button press after this closes an idle-open link
IDLE_REOPEN_GUARD_MS = 2000   # ignore lingering lift requests right after closing


class Bridge:
    def __init__(self, device: str | None, dry_run: bool, idle_lift: str,
                 follow_softphone_mute: bool, bus_name: str | None, phone=None):
        self.wanted = device
        self.idle_lift = idle_lift
        self.follow_mute = follow_softphone_mute
        self.dev: TelephonyDevice | None = None
        self.watch_id = 0

        self.incoming = False
        self.in_call = False
        self.hook = 0
        self.mute = False             # our view of the call's mute state
        self.last_inputs: dict[str, int] = {}
        self._last_raw: dict[int, bytes] = {}
        self._gap_timer = 0
        self._mute_follow_timer = 0
        self._mute_echo_until = 0
        self._answer_until = 0
        self.idle_open = False        # user lifted the headset without a call
        self._idle_opened_at = 0
        self._idle_closed_at = 0
        self._hangup_until = 0

        if phone is None:
            phone = TeamsSoftphone(dbus.SessionBus(), self.on_softphone,
                                   bus_name=bus_name, dry_run=dry_run)
        self.phone = phone

    # --- device lifecycle ----------------------------------------------------
    def connect(self) -> bool:
        """GLib timeout callback: returns True to keep retrying."""
        if self.dev is not None:
            return False
        info = pick_device(self.wanted)
        if info is None:
            return True
        try:
            self.dev = TelephonyDevice(info)
        except OSError as e:
            log.warning("%s nicht zu öffnen: %s", info.devnode, e)
            return True
        log.info("Headset: %s %s (%s) – Ausgänge: %s, Eingänge: %s",
                 info.devnode, info.id, info.name,
                 ",".join(sorted(self.dev.outputs)), ",".join(sorted(self.dev.inputs)))
        self.last_inputs = {}
        self._last_raw = {}
        self.hook = 0
        self.watch_id = GLib.io_add_watch(self.dev.fileno(), GLib.PRIORITY_DEFAULT,
                                          GLib.IO_IN | GLib.IO_ERR | GLib.IO_HUP, self._on_io)
        self.dev.reset_outputs()
        self._sync_outputs()
        return False

    def _drop_device(self, why: str) -> None:
        log.warning("Headset getrennt (%s), neuer Versuch alle %d s", why, RECONNECT_SECONDS)
        if self.watch_id:
            GLib.source_remove(self.watch_id)
            self.watch_id = 0
        if self.dev:
            self.dev.close()
            self.dev = None
        GLib.timeout_add_seconds(RECONNECT_SECONDS, self.connect)

    def _on_io(self, _fd, cond) -> bool:
        if cond & (GLib.IO_ERR | GLib.IO_HUP):
            self._drop_device("HUP")
            return False
        try:
            reports = self.dev.read_inputs()
        except OSError as e:
            self._drop_device(str(e))
            return False
        for rid, values, raw in reports:
            self.process_report(rid, values, raw)
        return True

    def process_report(self, rid: int, values: dict[str, int], raw: bytes) -> None:
        repeated = self._last_raw.get(rid) == raw
        self._last_raw[rid] = raw
        if repeated:
            self._on_repeat(rid)
        edge = False
        for name, value in values.items():
            prev = self.last_inputs.get(name, 0)
            self.last_inputs[name] = value
            if value != prev:
                edge = edge or name == "hook_request"
                self._on_input(name, prev, value)
        if values.get("hook_request") == 1 and not edge:
            self._hook_request_level()

    def _hook_request_level(self) -> None:
        """Jabra: the vendor hook request can stay at 1 after docking, so the
        next lift arrives without a 0→1 edge. Treat a fresh report with the bit
        set as a lift request while fully idle (not right after closing)."""
        if (self.idle_lift == "open" and not self.idle_open and not self.in_call
                and not self.ringing
                and self._now() - self._idle_closed_at > IDLE_REOPEN_GUARD_MS):
            self._hook_lifted("hook_request")

    def _on_repeat(self, rid: int) -> None:
        """Unchanged input report re-sent by the device."""
        log.debug("Report %d unverändert wiederholt", rid)
        if not (self.dev and self.dev.quirks.get("repeat_means_docked")):
            return
        hook = self.dev.inputs.get("hook")
        if (hook and hook.report_id == rid and self._idle_only()
                and self._now() - self._idle_opened_at > IDLE_TOGGLE_MIN_MS):
            self._close_idle("in die Ladeschale gelegt")

    def _out(self, **values: bool) -> None:
        if self.dev is None:
            return
        try:
            self.dev.set_outputs(**values)
        except OSError as e:
            self._drop_device(str(e))

    # --- headset → softphone -------------------------------------------------
    @property
    def ringing(self) -> bool:
        return self.incoming and not self.in_call

    def _on_input(self, name: str, prev: int, value: int) -> None:
        log.debug("Eingang %s %d→%d", name, prev, value)
        if name == "hook":
            self.hook = value
            if value:
                self._hook_lifted("hook")
            else:
                self._hook_dropped()
        elif self._idle_only() and name == "line" and prev and not value:
            # Jabra: in an idle-open link Hook does not echo; the link ending
            # (headset back in the cradle / button) shows up as Line 1→0.
            self._close_idle("Verbindung beendet (line)")
        elif (self._idle_only() and name == "hook_request" and value and not prev
              and self._now() - self._idle_opened_at > IDLE_TOGGLE_MIN_MS):
            self._close_idle("Taste erneut gedrückt")
        elif name in ("line", "hook_request") and value and not prev:
            # Jabra: answering while ringing raises Line; lifting/pressing while
            # idle only raises the vendor hook request.
            self._hook_lifted(name)
        elif name in ("phone_mute", "consumer_mute") and value and not prev:
            self._mute_pressed(name)

    def _hook_lifted(self, source: str) -> None:
        if self.ringing:
            if self._answering():
                return
            log.info("Headset abgehoben/Taste (%s) während Anruf klingelt → annehmen", source)
            self._answer_until = GLib.get_monotonic_time() // 1000 + ANSWER_TIMEOUT_MS
            self._out(off_hook=True, ring=False, ringer=False)
            if not self.phone.accept():
                self._answer_until = 0
                self._sync_outputs()
        elif self.in_call:
            if not self._hanging_up():
                self._out(off_hook=True)
        elif self.idle_lift == "open" and source in ("hook", "hook_request"):
            if not self.idle_open:
                log.info("Headset abgehoben ohne Anruf (%s) → Verbindung offen halten", source)
                self._idle_opened_at = self._now()
            self.idle_open = True
            self._out(off_hook=True)

    @staticmethod
    def _now() -> int:
        return GLib.get_monotonic_time() // 1000

    def _answering(self) -> bool:
        return self._now() < self._answer_until

    def _hanging_up(self) -> bool:
        return self._now() < self._hangup_until

    def _idle_only(self) -> bool:
        return self.idle_open and not self.in_call and not self.ringing

    def _close_idle(self, why: str) -> None:
        log.info("Headset im Leerlauf: %s → Verbindung schließen", why)
        self.idle_open = False
        self._idle_closed_at = self._now()
        self._out(off_hook=False)

    def _hook_dropped(self) -> None:
        self._idle_closed_at = self._now()
        self.idle_open = False
        self._answer_until = 0
        if self.in_call:
            log.info("Headset aufgelegt → Anruf beenden")
            # Teams keeps reporting inCall for a moment after LeaveCall; don't
            # re-assert Off-Hook (that would wake the headset again).
            self._hangup_until = self._now() + HANGUP_TIMEOUT_MS
            self._out(off_hook=False, mute=False)
            if not self.phone.hang_up():
                self._hangup_until = 0
                self._sync_outputs()
        elif self.ringing:
            log.info("Headset-Taste während Klingeln (aufgelegt) → ablehnen")
            self._out(ring=False, ringer=False, off_hook=False)
            self.phone.decline()
        else:
            self._out(off_hook=False)

    def _mute_pressed(self, source: str) -> None:
        if not self.in_call:
            log.info("Mute (%s) ohne Gespräch ignoriert", source)
            return
        self.mute = not self.mute
        log.info("Mute am Headset (%s) → Teams %s", source, "stumm" if self.mute else "laut")
        self._mute_echo_until = GLib.get_monotonic_time() // 1000 + MUTE_ECHO_IGNORE_MS
        self._out(mute=self.mute)
        if not self.phone.toggle_mute():
            self.mute = not self.mute
            self._out(mute=self.mute)

    # --- softphone → headset -------------------------------------------------
    def on_softphone(self, state: dict | None) -> None:
        if state is None:
            self.incoming = self.in_call = False
            self.mute = False
            self._cancel_gap()
            self._sync_outputs()
            return
        was_ringing, was_in_call = self.ringing, self.in_call
        self.incoming, self.in_call = state["incoming"], state["in_call"]

        if self.ringing and not was_ringing:
            log.info("Eingehender Anruf → Headset klingeln lassen")
        if self.in_call and not was_in_call:
            log.info("Gespräch aktiv")
            self.mute = state.get("mic") == "muted" and self.follow_mute
            self._answer_until = 0
            self._cancel_gap()
        if was_in_call and not self.in_call:
            log.info("Gespräch beendet")
            self.mute = False
            self.idle_open = False
            self._hangup_until = 0
            # the base sends a trailing vendor hook request after the call;
            # don't take it for a new lift
            self._idle_closed_at = self._now()
        if was_ringing and not self.ringing and not self.in_call:
            # Either declined/missed or the short gap before inCall arrives.
            self._cancel_gap()
            self._gap_timer = GLib.timeout_add(RING_GAP_GRACE_MS, self._gap_expired)
            self._out(ring=False, ringer=False)
            return

        if self.in_call and self.follow_mute:
            self._maybe_follow_mute(state.get("mic", "unknown"))
        self._sync_outputs()

    def _gap_expired(self) -> bool:
        self._gap_timer = 0
        if not self.in_call and not self.ringing:
            log.info("Anruf nicht angenommen/abgelehnt")
            self._sync_outputs()
        return False

    def _cancel_gap(self) -> None:
        if self._gap_timer:
            GLib.source_remove(self._gap_timer)
            self._gap_timer = 0

    def _maybe_follow_mute(self, mic: str) -> None:
        if self._mute_follow_timer:
            GLib.source_remove(self._mute_follow_timer)
            self._mute_follow_timer = 0
        if mic not in ("muted", "unmuted"):
            return
        if GLib.get_monotonic_time() // 1000 < self._mute_echo_until:
            return
        target = mic == "muted"
        if target == self.mute:
            return

        def apply() -> bool:
            self._mute_follow_timer = 0
            if self.in_call and self.phone.state.get("mic") == mic:
                log.info("Mute in Teams geändert → LED %s", "an" if target else "aus")
                self.mute = target
                self._out(mute=target)
            return False
        self._mute_follow_timer = GLib.timeout_add(MUTE_FOLLOW_STABLE_MS, apply)

    def _sync_outputs(self) -> None:
        # Note: on Jabra, Hook Switch mostly echoes our own Off-Hook output, so
        # it must not feed back into the decision here.
        off_hook = ((self.in_call and not self._hanging_up())
                    or self.idle_open or self._answering())
        self._out(ring=self.ringing, ringer=self.ringing, off_hook=off_hook,
                  mute=self.in_call and self.mute)


NOTIFY_DELAY_SECONDS = 20     # give the desktop's notification daemon time to start


def notify_config_problems(bridge: "Bridge") -> bool:
    """Show one desktop notification when Teams' D-Bus control is off."""
    bad = getattr(bridge.phone, "config_problems", None)
    if not bad:
        return False
    body = ("Die Headset-Tasten funktionieren erst, wenn die D-Bus-Steuerung "
            "in Teams for Linux eingeschaltet ist.\n\n"
            "Im Terminal ausführen: headset-call-bridge setup\n"
            "Danach Teams neu starten.")
    try:
        bus = dbus.SessionBus()
        obj = bus.get_object("org.freedesktop.Notifications", "/org/freedesktop/Notifications")
        dbus.Interface(obj, "org.freedesktop.Notifications").Notify(
            "headset-call-bridge", dbus.UInt32(0), "audio-headset",
            "Headset: Teams-Steuerung ist aus", body,
            dbus.Array([], signature="s"), dbus.Dictionary({}, signature="sv"),
            dbus.Int32(0))
    except dbus.DBusException as e:
        log.warning("Desktop-Benachrichtigung nicht möglich: %s", e.get_dbus_message())
    return False


def run_bridge(device: str | None, dry_run: bool, idle_lift: str,
               follow_softphone_mute: bool, bus_name: str | None) -> int:
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    loop = GLib.MainLoop()
    bridge = Bridge(device, dry_run, idle_lift, follow_softphone_mute, bus_name)
    GLib.timeout_add_seconds(NOTIFY_DELAY_SECONDS, notify_config_problems, bridge)
    if bridge.connect():
        log.info("Noch kein HID-Telefoniegerät gefunden, warte …")
        GLib.timeout_add_seconds(RECONNECT_SECONDS, bridge.connect)

    def stop(*_):
        log.info("Beende")
        if bridge.dev:
            try:
                bridge.dev.reset_outputs()
            except OSError:
                pass
        loop.quit()
        return False
    for sig in (signal.SIGINT, signal.SIGTERM):
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, stop)
    loop.run()
    return 0
