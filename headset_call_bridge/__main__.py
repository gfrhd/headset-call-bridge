"""headset-call-bridge command line."""

from __future__ import annotations

import argparse
import logging
import sys

from . import __version__


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="headset-call-bridge",
        description="Bridge USB HID telephony headsets to Teams for Linux (D-Bus).")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true", help="debug logging (raw HID reports)")
    p.add_argument("--device", metavar="VID:PID|/dev/hidrawN",
                   help="use this device instead of the first telephony device")
    sub = p.add_subparsers(dest="cmd")

    run = sub.add_parser("run", help="run the bridge (default)")
    run.add_argument("--dry-run", action="store_true",
                     help="log actions but do not call the softphone")
    run.add_argument("--idle-lift", choices=["open", "ignore"], default="open",
                     help="lifting the headset without a call: keep the radio link open "
                          "(acknowledge off-hook, like on Windows) or ignore it")
    run.add_argument("--follow-softphone-mute", action="store_true",
                     help="mirror mute changes made in the softphone UI on the headset LED "
                          "(Teams derives this from mic level, so it can be wrong)")
    run.add_argument("--bus-name", default=None,
                     help="Teams for Linux D-Bus name (config: dbusControl.busName)")

    st = sub.add_parser("setup", help="enable D-Bus control in your Teams for Linux config")
    st.add_argument("--variant", choices=["native", "flatpak", "snap"],
                    help="only this Teams variant (default: all installed)")

    sub.add_parser("list", help="list HID telephony devices and their fields")
    pr = sub.add_parser("probe", help="pulse ring/off-hook/mute and print button events")
    pr.add_argument("--seconds", type=int, default=45)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s.%(msecs)03d %(levelname)s %(name)s: %(message)s",
                        datefmt="%H:%M:%S", stream=sys.stdout)

    if args.cmd == "setup":
        from .setup import run_setup
        return run_setup(args.variant)
    if args.cmd == "list":
        from .probe import list_devices
        return list_devices()
    if args.cmd == "probe":
        from .probe import probe
        return probe(args.device, args.seconds)

    from .bridge import run_bridge
    return run_bridge(device=args.device,
                      dry_run=getattr(args, "dry_run", False),
                      idle_lift=getattr(args, "idle_lift", "open"),
                      follow_softphone_mute=getattr(args, "follow_softphone_mute", False),
                      bus_name=getattr(args, "bus_name", None))


if __name__ == "__main__":
    sys.exit(main())
