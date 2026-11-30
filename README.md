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

## Install

From the apt repository (Debian, Ubuntu, Linux Mint; updates come with `apt upgrade`):

```bash
sudo curl -fsSLo /etc/apt/keyrings/headset-call-bridge.asc https://gfrhd.github.io/headset-call-bridge/key.asc
echo "deb [signed-by=/etc/apt/keyrings/headset-call-bridge.asc] https://gfrhd.github.io/headset-call-bridge stable main" | sudo tee /etc/apt/sources.list.d/headset-call-bridge.list
sudo apt update
sudo apt install headset-call-bridge
headset-call-bridge setup      # once per user: enables Teams' D-Bus control
```

Signing key fingerprint: `39FE 5341 46E9 5DBC CA96  DD2B C98B 3B51 B95C 4AA7`
(also in [`apt/key.asc`](apt/key.asc)).

Or download the `.deb` from the [releases](https://github.com/gfrhd/headset-call-bridge/releases)
and install it with `sudo apt install ./headset-call-bridge_<version>_all.deb`.

Then restart Teams for Linux (quit it from the tray as well). The bridge runs
as a systemd user service and starts with every login; to start it right away
without logging in again: `systemctl --user start headset-call-bridge`.

The package also

- grants the logged-in user access to the headset (udev `uaccess`, no `chmod 666`),
- detaches the kernel's headset mute LED from the system's audio-mute trigger
  (otherwise muting the speakers overwrites Off-Hook/Ring and can drop a call),
- disables `KEY_MICMUTE` for these headsets (otherwise the desktop also mutes the
  system microphone on every mute press and drifts out of sync with Teams).

If Teams' D-Bus control is off, the bridge logs a warning and shows a desktop
notification after login.

## Teams for Linux variants

| Variant | Config file | Status |
|---|---|---|
| .deb / .rpm / AppImage | `~/.config/teams-for-linux/config.json` | tested |
| Flatpak | `~/.var/app/com.github.IsmaelMartinez.teams_for_linux/config/teams-for-linux/config.json` | should work, untested |
| Snap | `~/snap/teams-for-linux/current/.config/teams-for-linux/config.json` | untested; depends on the snap's D-Bus permissions |

`headset-call-bridge setup` detects installed variants and edits the right file
(a backup `config.json.bak-<timestamp>` is written next to it).

## Usage

```bash
headset-call-bridge list            # show detected devices and fields
headset-call-bridge setup           # enable D-Bus control in your Teams config
journalctl --user -u headset-call-bridge -f

# diagnostics: stop the service first
systemctl --user stop headset-call-bridge
headset-call-bridge probe           # pulse ring/off-hook/mute, print button events
headset-call-bridge -v run          # run in the foreground with raw HID logging
```

Options for `run`: `--dry-run`, `--idle-lift open|ignore`, `--follow-softphone-mute`,
`--bus-name NAME` (matches `dbusControl.busName`), `--device VID:PID`.

## Build

```bash
scripts/build-deb.sh                # needs debhelper; result in dist/
python3 -m unittest                 # tests
```

## Tested devices

| Device | VID:PID | Status |
|---|---|---|
| Jabra PRO 930 (DECT) | 0b0e:1016 | fully working: ring on incoming call, answer and hang up with the headset button, mute, cradle lift/dock |

## License

MIT
