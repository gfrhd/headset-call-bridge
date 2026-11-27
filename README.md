# headset-call-bridge

Brings USB HID telephony headsets (DECT bases, USB dongles, wired USB headsets)
to life with [Teams for Linux](https://github.com/IsmaelMartinez/teams-for-linux):

- incoming call → headset rings / wakes from standby
- lift headset or press its call button → answer; put it back → hang up / decline
- headset mute button → mutes Teams, mute LED follows
- lifting the headset without a call keeps the radio link open (like on Windows)

It reads the device's HID report descriptor and uses the standard Telephony
(0x0B) and LED (0x08) usages, so it is not tied to one vendor. Bluetooth
headsets without a USB dongle are not HID telephony devices and are not covered.

## Requirements

- Teams for Linux ≥ 2.32 with `"dbusControl": { "enabled": true }` in `~/.config/teams-for-linux/config.json`
- `python3-dbus`, `python3-gi`
- write access to the headset's `/dev/hidraw*` node (see `data/70-headset-call-bridge.rules`)

## Usage

```bash
python3 -m headset_call_bridge list            # show detected devices and fields
python3 -m headset_call_bridge probe           # pulse ring/off-hook/mute, print button events
python3 -m headset_call_bridge run --dry-run   # log only, do not control Teams
python3 -m headset_call_bridge run             # run the bridge
```

Options for `run`: `--idle-lift open|ignore`, `--follow-softphone-mute`,
`--bus-name NAME` (matches `dbusControl.busName`), `--device VID:PID`.

## Tested devices

| Device | VID:PID | Status |
|---|---|---|
| Jabra PRO 930 (DECT) | 0b0e:1016 | wake on call, mute, hang up, cradle lift/dock work; answering an incoming call not yet verified |

## License

MIT
