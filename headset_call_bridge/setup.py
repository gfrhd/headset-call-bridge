"""`headset-call-bridge setup`: enable Teams for Linux's D-Bus control for the
current user. Run by the user, never by the package (configs live in $HOME)."""

from __future__ import annotations

import subprocess

from .softphone import teams_config as tc


def _teams_running() -> bool:
    try:
        return subprocess.run(["pgrep", "-f", "teams-for-linux"],
                              capture_output=True).returncode == 0
    except OSError:
        return False


def run_setup(variant: str | None = None) -> int:
    found = tc.find_installations()
    if variant:
        found = [i for i in found if i.variant == variant] or \
                [tc.Installation(variant, tc.config_path(variant))]
    if not found:
        print("Teams for Linux nicht gefunden (weder deb/AppImage noch Flatpak oder Snap).\n"
              "Mit --variant native|flatpak|snap lässt sich die Konfiguration trotzdem anlegen.")
        return 1

    changed = False
    rc = 0
    for inst in found:
        inst.state, inst.error = tc.read_state(inst.config)
        if inst.state == tc.ENABLED:
            print(f"✓ {inst.label}: D-Bus-Steuerung ist bereits an ({inst.config})")
            continue
        try:
            backup = tc.enable(inst)
        except (ValueError, OSError) as e:
            print(f"✗ {inst.label}: {inst.config} nicht geändert: {e}")
            rc = 1
            continue
        changed = True
        print(f"✓ {inst.label}: D-Bus-Steuerung eingeschaltet ({inst.config})")
        if backup:
            print(f"  Sicherung: {backup}")

    if changed:
        if _teams_running():
            print("\nTeams läuft gerade: bitte Teams beenden (auch aus dem Tray) und neu starten.")
        else:
            print("\nBeim nächsten Start von Teams ist die Steuerung aktiv.")
    return rc
