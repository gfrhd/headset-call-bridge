"""Discovery and raw I/O for USB HID telephony devices via /dev/hidraw*."""

from __future__ import annotations

import errno
import logging
import os
import pathlib
from dataclasses import dataclass

from . import hiddesc as h
from . import quirks

log = logging.getLogger(__name__)

SYS_HIDRAW = pathlib.Path("/sys/class/hidraw")

# Semantic names → (kind, usage page, usage). Order matters for "first match".
OUTPUTS = {
    "off_hook": [(h.PAGE_LED, h.LED_OFF_HOOK)],
    "ring": [(h.PAGE_LED, h.LED_RING)],
    "ringer": [(h.PAGE_TELEPHONY, h.TEL_RINGER)],
    "mute": [(h.PAGE_LED, h.LED_MUTE)],
    "hold": [(h.PAGE_LED, h.LED_HOLD)],
    "online": [(h.PAGE_LED, h.LED_ONLINE)],
}
INPUTS = {
    "hook": [(h.PAGE_TELEPHONY, h.TEL_HOOK_SWITCH)],
    "phone_mute": [(h.PAGE_TELEPHONY, h.TEL_PHONE_MUTE)],
    "consumer_mute": [(h.PAGE_CONSUMER, h.CONS_MUTE)],
    "flash": [(h.PAGE_TELEPHONY, h.TEL_FLASH)],
    "redial": [(h.PAGE_TELEPHONY, h.TEL_REDIAL)],
    "line": [(h.PAGE_TELEPHONY, h.TEL_LINE)],
    "speaker": [(h.PAGE_TELEPHONY, h.TEL_SPEAKER_PHONE)],
    "volume_up": [(h.PAGE_CONSUMER, h.CONS_VOLUME_UP)],
    "volume_down": [(h.PAGE_CONSUMER, h.CONS_VOLUME_DOWN)],
}


@dataclass
class DeviceInfo:
    devnode: str
    vid: int
    pid: int
    name: str
    descriptor: h.Descriptor

    @property
    def id(self) -> str:
        return f"{self.vid:04x}:{self.pid:04x}"


def _uevent(path: pathlib.Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(errors="replace").splitlines():
        k, _, v = line.partition("=")
        out[k] = v
    return out


def enumerate_devices(telephony_only: bool = True) -> list[DeviceInfo]:
    found = []
    if not SYS_HIDRAW.is_dir():
        return found
    for node in sorted(SYS_HIDRAW.iterdir(), key=lambda p: (len(p.name), p.name)):
        try:
            ev = _uevent(node / "device" / "uevent")
            desc = h.parse((node / "device" / "report_descriptor").read_bytes())
        except OSError:
            continue
        if telephony_only and not desc.is_telephony():
            continue
        # HID_ID=0003:00000B0E:00001016
        try:
            _bus, vid, pid = ev.get("HID_ID", "0:0:0").split(":")
            vid_i, pid_i = int(vid, 16), int(pid, 16)
        except ValueError:
            vid_i = pid_i = 0
        found.append(DeviceInfo(f"/dev/{node.name}", vid_i, pid_i, ev.get("HID_NAME", "?"), desc))
    return found


def pick_device(wanted: str | None = None) -> DeviceInfo | None:
    for dev in enumerate_devices():
        if wanted is None or wanted.lower() in (dev.id, dev.devnode):
            return dev
    return None


class TelephonyDevice:
    """An opened HID telephony device with named inputs/outputs."""

    def __init__(self, info: DeviceInfo):
        self.info = info
        d = info.descriptor
        self.outputs = {name: f for name, keys in OUTPUTS.items()
                        if (f := _first(d, h.OUTPUT, keys)) is not None}
        self.quirks = quirks.for_device(info.vid, info.pid)
        inputs = {**INPUTS, **self.quirks.get("extra_inputs", {})}
        self.inputs = {name: f for name, keys in inputs.items()
                       if (f := _first(d, h.INPUT, keys)) is not None}
        # current output report payloads, per report ID
        self._out: dict[int, bytearray] = {
            f.report_id: bytearray(d.report_len(h.OUTPUT, f.report_id))
            for f in self.outputs.values()
        }
        self.fd = os.open(info.devnode, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)

    def close(self) -> None:
        if self.fd >= 0:
            try:
                os.close(self.fd)
            finally:
                self.fd = -1

    def fileno(self) -> int:
        return self.fd

    def set_outputs(self, **values: bool) -> None:
        """Set named outputs (e.g. ring=True, off_hook=False) and send changed reports."""
        dirty = set()
        for name, value in values.items():
            f = self.outputs.get(name)
            if f is None:
                continue
            buf = self._out[f.report_id]
            if h.extract(bytes(buf), f) != int(value):
                h.insert(buf, f, int(value))
                dirty.add(f.report_id)
        for rid in sorted(dirty):
            self._write(rid)

    def reset_outputs(self) -> None:
        for rid, buf in self._out.items():
            buf[:] = bytes(len(buf))
            self._write(rid)

    def output_state(self) -> dict[str, int]:
        return {n: h.extract(bytes(self._out[f.report_id]), f) for n, f in self.outputs.items()}

    def _write(self, rid: int) -> None:
        payload = bytes(self._out[rid])
        # hidraw always expects the report number as first byte (0 if unused)
        data = bytes([rid]) + payload
        log.debug("HID out %s", data.hex(" "))
        os.write(self.fd, data)

    def read_inputs(self) -> list[tuple[int, dict[str, int], bytes]]:
        """Drain pending input reports. Returns [(report_id, {name: value}, raw)].

        Only names present in that report are included. Raises OSError(ENODEV)
        when the device is gone.
        """
        out = []
        while True:
            try:
                data = os.read(self.fd, 64)
            except BlockingIOError:
                return out
            except OSError as e:
                if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    return out
                raise
            if not data:
                raise OSError(errno.ENODEV, "device gone")
            if self.info.descriptor.uses_report_ids:
                rid, payload = data[0], data[1:]
            else:
                rid, payload = 0, data
            log.debug("HID in  %s", data.hex(" "))
            values = {n: h.extract(payload, f) for n, f in self.inputs.items()
                      if f.report_id == rid}
            out.append((rid, values, data))


def _first(d: h.Descriptor, kind: str, keys) -> h.Field | None:
    for page, usage in keys:
        f = d.find(kind, page, usage)
        if f is not None:
            return f
    return None
