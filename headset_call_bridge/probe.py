"""Interactive diagnostics: list devices, pulse outputs, simulate a call, print raw inputs."""

from __future__ import annotations

import select
import time

from . import hiddesc as h
from .device import TelephonyDevice, enumerate_devices, pick_device

_PAGE_NAMES = {h.PAGE_LED: "LED", h.PAGE_TELEPHONY: "Tel", h.PAGE_CONSUMER: "Cons",
               h.PAGE_BUTTON: "Btn", h.PAGE_GENERIC_DESKTOP: "GD"}


def _usage(page: int, usage: int) -> str:
    return f"{_PAGE_NAMES.get(page, f'0x{page:04x}')}:0x{usage:02x}"


def list_devices(verbose: bool = True) -> int:
    devs = enumerate_devices()
    if not devs:
        print("Kein HID-Telefoniegerät gefunden.")
        return 1
    for d in devs:
        print(f"{d.devnode}  {d.id}  {d.name}")
        if not verbose:
            continue
        print("  Collections:", ", ".join(_usage(p, u) for p, u in d.descriptor.top_collections))
        for f in d.descriptor.fields:
            if not f.variable:
                continue
            print(f"  {f.kind:<7} id={f.report_id} bit={f.bit_offset:<3} "
                  f"{_usage(f.usage_page, f.usage):<12} {'rel' if f.relative else 'abs'}")
        try:
            dev = TelephonyDevice(d)
        except OSError as e:
            print(f"  ! Öffnen fehlgeschlagen: {e} (udev-Regel/Rechte prüfen)")
            continue
        print("  Ausgänge:", ", ".join(sorted(dev.outputs)) or "-")
        print("  Eingänge:", ", ".join(sorted(dev.inputs)) or "-")
        dev.close()
    return 0


class _Watcher:
    def __init__(self, dev: TelephonyDevice):
        self.dev = dev
        self.t0 = time.monotonic()
        self.last: dict[str, int] = {}

    def listen(self, seconds: float, until=None):
        """Print every input report (raw + decoded changes). Stops early when
        until(changed: dict) returns True; returns that dict, else None."""
        end = time.monotonic() + seconds
        while (remaining := end - time.monotonic()) > 0:
            r, _, _ = select.select([self.dev.fileno()], [], [], remaining)
            if not r:
                continue
            for rid, values, raw in self.dev.read_inputs():
                changed = {k: v for k, v in values.items() if self.last.get(k) != v}
                self.last.update(values)
                desc = " ".join(f"{k}={v}" for k, v in changed.items())
                print(f"  +{time.monotonic() - self.t0:7.2f}s  [{raw.hex(' ')}]  id={rid} {desc}",
                      flush=True)
                if until and until(changed):
                    return changed
        return None


def _ask(question: str) -> None:
    try:
        answer = input(f"  ? {question} ")
    except EOFError:
        answer = ""
    print(f"    Antwort: {answer or '-'}", flush=True)


def probe(wanted: str | None, listen_seconds: int = 45) -> int:
    info = pick_device(wanted)
    if info is None:
        print("Kein HID-Telefoniegerät gefunden.")
        return 1
    dev = TelephonyDevice(info)
    w = _Watcher(dev)
    print(f"Gerät: {info.devnode} {info.id} {info.name}\n")
    try:
        input("Teil 1: Signale einzeln. Headset in die Ladeschale legen, dann Enter … ")
        for name in ("ring", "ringer", "off_hook"):
            if name not in dev.outputs:
                continue
            print(f"\n- {name} AN für 4 s", flush=True)
            dev.set_outputs(**{name: True})
            w.listen(4)
            dev.set_outputs(**{name: False})
            w.listen(1.5)
            _ask(f"Hat das Headset bei '{name}' reagiert (klingeln, piepen, LED, aufwachen)?")

        print("\nTeil 2: Anruf-Simulation.")
        input("Headset in die Ladeschale legen, dann Enter. Es klingelt gleich wie bei einem Anruf … ")
        dev.set_outputs(ring=True, ringer=True)
        print("  Klingeln AN. Headset abnehmen bzw. Taste drücken, um 'anzunehmen' (max. 30 s).",
              flush=True)
        got = w.listen(30, until=lambda c: c.get("hook") == 1 or c.get("line") == 1)
        dev.set_outputs(ring=False, ringer=False)
        if got is None:
            print("  Keine Annahme erkannt.")
        else:
            dev.set_outputs(off_hook=True)
            print("  → off_hook=1 gesendet (Gespräch simuliert)\n"
                  "  Jetzt: 1) Mute drücken, 3 s warten, Mute erneut drücken\n"
                  "         2) Taste drücken zum Auflegen\n"
                  "         3) Headset in die Ladeschale legen  (max. 45 s)", flush=True)
            mute = False

            def on_change(c: dict) -> bool:
                nonlocal mute
                if c.get("phone_mute") == 1 or c.get("consumer_mute") == 1:
                    mute = not mute
                    dev.set_outputs(mute=mute)
                    print(f"           → mute-LED={int(mute)} gesendet", flush=True)
                if c.get("hook") == 0:
                    dev.set_outputs(off_hook=False, mute=False)
                    print("           → off_hook=0 gesendet (aufgelegt)", flush=True)
                return False
            w.listen(45, until=on_change)
            _ask("Wurde Mute am Headset hörbar/sichtbar bestätigt? Hat Auflegen funktioniert?")

        print(f"\nTeil 3: freies Mitlesen ({listen_seconds} s) ohne Host-Reaktion. "
              "Headset abnehmen/zurücklegen, Tasten probieren.", flush=True)
        w.listen(listen_seconds)
    except KeyboardInterrupt:
        print("\nabgebrochen")
    finally:
        dev.reset_outputs()
        dev.close()
    return 0
