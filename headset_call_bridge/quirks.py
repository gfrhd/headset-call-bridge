"""Per-vendor/device deviations from plain HID telephony behaviour.

Each entry may add extra named inputs/outputs (vendor usages located via the
report descriptor, never hard-coded bit positions).
"""

from __future__ import annotations

# Jabra/GN mirror the telephony collection on vendor pages 0xFF30 (input) and
# 0xFF40 (output). Observed on the PRO 930 (0b0e:1016): lifting the headset or
# pressing its button while idle only shows up as vendor Hook Switch
# (0xFF30:0x20), pulsing for ~2 s. The standard collection stays silent until
# the host sets Off-Hook. During ringing, answering raises Line (0x0B:0x2A);
# Hook Switch (0x0B:0x20) then just echoes the host's Off-Hook LED until the
# user hangs up.
#
# Putting the headset back into the cradle during an idle-open link changes no
# bit at all: the base just re-sends the unchanged telephony input report.
_JABRA = {
    "extra_inputs": {"hook_request": [(0xFF30, 0x20)]},
    "repeat_means_docked": True,
}

QUIRKS: dict[int, dict] = {
    0x0B0E: _JABRA,          # whole vendor
}


def for_device(vid: int, pid: int) -> dict:
    return QUIRKS.get((vid << 16) | pid) or QUIRKS.get(vid) or {}
