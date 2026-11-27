"""State machine tests replaying the sequences observed on a Jabra PRO 930."""

import unittest

from headset_call_bridge.bridge import Bridge


class _HookField:
    report_id = 2


class FakeDevice:
    def __init__(self):
        self.out = {"ring": 0, "ringer": 0, "off_hook": 0, "mute": 0}
        self.quirks = {"repeat_means_docked": True}
        self.inputs = {"hook": _HookField()}

    def set_outputs(self, **v):
        for k, val in v.items():
            self.out[k] = int(val)

    def output_state(self):
        return dict(self.out)


class FakePhone:
    def __init__(self):
        self.calls = []
        self.state = {"incoming": False, "in_call": False, "mic": "unknown"}

    def accept(self):
        self.calls.append("accept")
        return True

    def decline(self):
        self.calls.append("decline")
        return True

    def hang_up(self):
        self.calls.append("hang_up")
        return True

    def toggle_mute(self):
        self.calls.append("toggle_mute")
        return True


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.phone = FakePhone()
        self.b = Bridge(None, False, "open", False, None, phone=self.phone)
        self.dev = FakeDevice()
        self.b.dev = self.dev

    def teams(self, incoming=False, in_call=False, mic="unknown"):
        self.phone.state = {"incoming": incoming, "in_call": in_call, "mic": mic}
        self.b.on_softphone(dict(self.phone.state))

    def hid(self, **values):
        for name, value in values.items():
            prev = self.b.last_inputs.get(name, 0)
            self.b.last_inputs[name] = value
            if prev != value:
                self.b._on_input(name, prev, value)

    def test_incoming_rings_and_line_answers(self):
        self.teams(incoming=True)
        self.assertEqual((self.dev.out["ring"], self.dev.out["ringer"]), (1, 1))
        # Jabra: answering raises Line, then Hook echoes our Off-Hook
        self.hid(line=1)
        self.assertEqual(self.phone.calls, ["accept"])
        self.assertEqual(self.dev.out, {"ring": 0, "ringer": 0, "off_hook": 1, "mute": 0})
        self.hid(hook=1)
        self.assertEqual(self.phone.calls, ["accept"])  # echo must not answer twice
        # Teams gap: neither incoming nor inCall, Off-Hook must stay
        self.teams()
        self.assertEqual(self.dev.out["off_hook"], 1)
        self.teams(in_call=True)
        self.assertEqual(self.dev.out["off_hook"], 1)

    def test_mute_and_hangup_from_headset(self):
        self.teams(in_call=True)
        self.hid(hook=1, line=1)
        self.hid(phone_mute=1)
        self.hid(phone_mute=0)
        self.assertEqual(self.dev.out["mute"], 1)
        self.hid(phone_mute=1)
        self.hid(phone_mute=0)
        self.assertEqual(self.dev.out["mute"], 0)
        self.assertEqual(self.phone.calls, ["toggle_mute", "toggle_mute"])
        self.hid(hook=0)
        self.assertEqual(self.phone.calls[-1], "hang_up")
        self.assertEqual(self.dev.out["off_hook"], 0)

    def test_call_ended_in_teams_releases_headset(self):
        self.teams(in_call=True)
        self.hid(hook=1)            # echo of our Off-Hook
        self.teams()                # ended in the Teams UI
        self.assertEqual(self.dev.out["off_hook"], 0)
        self.hid(hook=0)            # echo
        self.assertEqual(self.phone.calls, [])

    def test_idle_lift_opens_link(self):
        self.hid(hook_request=1)
        self.assertEqual(self.dev.out["off_hook"], 1)
        self.hid(hook_request=0)    # vendor pulse ends after ~2 s
        self.hid(hook=1)            # echo
        self.assertEqual(self.dev.out["off_hook"], 1)
        self.hid(hook=0)            # user pressed button / back in cradle
        self.assertEqual(self.dev.out["off_hook"], 0)
        self.assertEqual(self.phone.calls, [])

    def test_hangup_does_not_rewake_while_teams_lags(self):
        # Observed: after LeaveCall Teams still reports inCall=true (mic off) once.
        self.teams(in_call=True, mic="unmuted")
        self.hid(hook=1, line=1)
        self.hid(hook=0)
        self.assertEqual(self.phone.calls, ["hang_up"])
        self.teams(in_call=True, mic="off")
        self.assertEqual(self.dev.out["off_hook"], 0)
        self.hid(hook=1)            # must not re-assert either
        self.assertEqual(self.dev.out["off_hook"], 0)
        self.teams()
        self.assertEqual(self.dev.out["off_hook"], 0)

    def test_idle_link_closed_by_line_drop(self):
        # Observed: idle-open link, Hook does not echo, Line goes 1 then 0.
        self.hid(hook_request=1)
        self.hid(line=1)
        self.assertEqual(self.dev.out["off_hook"], 1)
        self.hid(line=0)
        self.assertEqual(self.dev.out["off_hook"], 0)
        self.assertFalse(self.b.idle_open)

    def test_idle_link_closed_by_cradle_repeat(self):
        # Observed: back in the cradle, the base re-sends "02 0a 00" unchanged.
        self.hid(hook_request=1)
        self.hid(line=1)
        self.b._on_repeat(2)        # immediately after opening: ignored
        self.assertEqual(self.dev.out["off_hook"], 1)
        self.b._idle_opened_at -= 10_000
        self.b._on_repeat(4)        # other report: ignored
        self.assertEqual(self.dev.out["off_hook"], 1)
        self.b._on_repeat(2)
        self.assertEqual(self.dev.out["off_hook"], 0)

    def replay(self, *reports):
        """Feed raw Jabra PRO 930 reports through the real decoding path."""
        for hexstr in reports:
            raw = bytes.fromhex(hexstr)
            rid = raw[0]
            if rid == 2:
                v = {"hook": raw[1] & 1, "line": raw[1] >> 3 & 1, "phone_mute": raw[1] >> 4 & 1}
            else:
                v = {"hook_request": raw[1] & 1}
            self.b.process_report(rid, v, raw)

    def test_full_idle_cycle_from_log(self):
        # 23:05:33 lift … 23:05:40 cradle, then lift again (vendor bit stuck at 1)
        self.replay("040100", "020200", "040500", "041500", "020a00")
        self.assertTrue(self.b.idle_open)
        self.b._idle_opened_at -= 10_000
        self.replay("020a00")                       # cradle
        self.assertFalse(self.b.idle_open)
        self.replay("040500", "020200", "020000", "040100")  # trailing, stuck bit
        self.assertFalse(self.b.idle_open)          # guard: no immediate re-open
        self.assertEqual(self.dev.out["off_hook"], 0)
        self.b._idle_closed_at -= 10_000
        self.replay("040100")                       # next lift, no 0→1 edge
        self.assertTrue(self.b.idle_open)
        self.assertEqual(self.dev.out["off_hook"], 1)

    def test_no_rewake_after_headset_hangup_from_log(self):
        # 23:08:25: hang up via button, Teams ends the call, base trails "04 11 00"
        self.teams(in_call=True, mic="unmuted")
        self.replay("020100", "020300", "040500", "041500", "020b00")
        self.replay("020a00")                       # button → hook 1→0
        self.assertEqual(self.phone.calls, ["hang_up"])
        self.teams(in_call=True, mic="off")
        self.teams()
        self.replay("020800", "041100")
        self.assertFalse(self.b.idle_open)
        self.assertEqual(self.dev.out["off_hook"], 0)

    def test_idle_lift_ignore(self):
        self.b.idle_lift = "ignore"
        self.hid(hook_request=1)
        self.assertEqual(self.dev.out["off_hook"], 0)

    def test_mute_without_call_ignored(self):
        self.hid(phone_mute=1)
        self.assertEqual(self.phone.calls, [])


if __name__ == "__main__":
    unittest.main()
