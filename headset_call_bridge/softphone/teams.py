"""Teams for Linux backend via its D-Bus control API (dbusControl.enabled)."""

from __future__ import annotations

import json
import logging
from typing import Callable

import dbus

from . import teams_config

log = logging.getLogger(__name__)

DEFAULT_BUS_NAME = "com.github.IsmaelMartinez.teams_for_linux"
OBJECT_PATH = "/com/github/IsmaelMartinez/teams_for_linux"
INTERFACE = "com.github.IsmaelMartinez.teams_for_linux.Control"


def check_config() -> list[teams_config.Installation]:
    """Log every installed Teams variant whose D-Bus control is not enabled.
    Returns those installations (empty when all is fine)."""
    found = teams_config.find_installations()
    if not found:
        log.warning("Teams for Linux scheint nicht installiert zu sein.")
        return []
    bad = [i for i in found if i.state != teams_config.ENABLED]
    for i in bad:
        reason = {teams_config.MISSING: "config.json fehlt",
                  teams_config.DISABLED: "dbusControl ist aus",
                  teams_config.INVALID: f"config.json ungültig ({i.error})"}[i.state]
        log.warning("%s: %s (%s). Abhilfe: 'headset-call-bridge setup', "
                    "danach Teams neu starten.", i.label, reason, i.config)
    return bad


class TeamsSoftphone:
    """Emits on_state(dict) with keys incoming/in_call/mic ('muted'|'unmuted'|'off'|'unknown'),
    or on_state(None) when Teams disappears."""

    name = "Teams for Linux"

    def __init__(self, bus: dbus.SessionBus, on_state: Callable[[dict | None], None],
                 bus_name: str | None = None, dry_run: bool = False):
        self.bus = bus
        self.bus_name = bus_name or DEFAULT_BUS_NAME
        self.on_state = on_state
        self.dry_run = dry_run
        self.state = {"incoming": False, "in_call": False, "mic": "unknown"}
        self.available = False
        self.config_problems = check_config()
        for sig in ("StateChanged", "IncomingCallChanged", "InCallChanged", "MicrophoneControlChanged"):
            bus.add_signal_receiver(self._make_handler(sig), signal_name=sig,
                                    dbus_interface=INTERFACE, path=OBJECT_PATH,
                                    bus_name=self.bus_name)
        bus.watch_name_owner(self.bus_name, self._owner_changed)

    # --- actions -----------------------------------------------------------
    def _call(self, method: str, *args) -> bool:
        if self.dry_run:
            log.info("[dry-run] %s%s", method, args or "")
            return True
        if not self.available:
            log.warning("%s: Teams nicht erreichbar", method)
            return False
        try:
            obj = self.bus.get_object(self.bus_name, OBJECT_PATH)
            res = bool(obj.get_dbus_method(method, INTERFACE)(*args, timeout=5))
            log.info("Teams %s → %s", method, res)
            return res
        except dbus.DBusException as e:
            log.warning("Teams %s fehlgeschlagen: %s", method, e.get_dbus_message())
            return False

    def accept(self) -> bool:
        return self._call("AcceptAudio")

    def decline(self) -> bool:
        return self._call("DeclineCall")

    def hang_up(self) -> bool:
        return self._call("LeaveCall")

    def toggle_mute(self) -> bool:
        return self._call("ToggleMute")

    # --- state -------------------------------------------------------------
    def _owner_changed(self, owner: str) -> None:
        self.available = bool(owner)
        if owner:
            log.info("Teams verbunden (%s)", owner)
            self._refresh()
        else:
            log.info("Teams nicht (mehr) auf dem Bus")
            self.state = {"incoming": False, "in_call": False, "mic": "unknown"}
            self.on_state(None)

    def _refresh(self) -> None:
        try:
            obj = self.bus.get_object(self.bus_name, OBJECT_PATH)
            raw = obj.get_dbus_method("GetState", INTERFACE)(timeout=5)
            self._apply_snapshot(str(raw))
        except dbus.DBusException as e:
            log.warning("GetState fehlgeschlagen: %s", e.get_dbus_message())

    def _apply_snapshot(self, raw: str) -> None:
        try:
            s = json.loads(raw)
        except ValueError:
            return
        if not isinstance(s, dict) or "error" in s:
            return
        new = dict(self.state)
        if "incomingCall" in s:
            new["incoming"] = bool(s["incomingCall"])
        if "inCall" in s:
            new["in_call"] = bool(s["inCall"])
        if "microphoneControlState" in s:
            new["mic"] = str(s["microphoneControlState"])
        self._update(new)

    def _make_handler(self, sig: str):
        def handler(value, *_):
            if sig == "StateChanged":
                self._apply_snapshot(str(value))
                return
            new = dict(self.state)
            if sig == "IncomingCallChanged":
                new["incoming"] = bool(value)
            elif sig == "InCallChanged":
                new["in_call"] = bool(value)
            elif sig == "MicrophoneControlChanged":
                new["mic"] = str(value)
            self._update(new)
        return handler

    def _update(self, new: dict) -> None:
        if new != self.state:
            log.debug("Teams-Zustand %s", new)
            self.state = new
            self.on_state(dict(new))
