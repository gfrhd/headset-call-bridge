import pathlib
import unittest

from headset_call_bridge import hiddesc as h

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


class JabraPro930Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = h.parse((FIXTURES / "jabra_pro_930_0b0e_1016.bin").read_bytes())

    def test_is_telephony(self):
        self.assertTrue(self.d.is_telephony())
        self.assertIn((h.PAGE_TELEPHONY, h.TEL_HEADSET), self.d.top_collections)
        self.assertTrue(self.d.uses_report_ids)

    def test_output_leds(self):
        expected = {
            (h.PAGE_LED, h.LED_OFF_HOOK): 0,
            (h.PAGE_LED, h.LED_SPEAKER): 1,
            (h.PAGE_LED, h.LED_MUTE): 2,
            (h.PAGE_LED, h.LED_RING): 3,
            (h.PAGE_LED, h.LED_HOLD): 4,
            (h.PAGE_LED, h.LED_MICROPHONE): 5,
            (h.PAGE_LED, h.LED_ONLINE): 6,
            (h.PAGE_TELEPHONY, h.TEL_RINGER): 7,
        }
        for (page, usage), bit in expected.items():
            f = self.d.find(h.OUTPUT, page, usage)
            self.assertIsNotNone(f, (page, usage))
            self.assertEqual((f.report_id, f.bit_offset, f.bit_size), (2, bit, 1), (page, usage))
        self.assertEqual(self.d.report_len(h.OUTPUT, 2), 2)

    def test_inputs(self):
        hook = self.d.find(h.INPUT, h.PAGE_TELEPHONY, h.TEL_HOOK_SWITCH)
        mute = self.d.find(h.INPUT, h.PAGE_TELEPHONY, h.TEL_PHONE_MUTE)
        self.assertEqual((hook.report_id, hook.bit_offset, hook.relative), (2, 0, False))
        self.assertEqual((mute.report_id, mute.bit_offset, mute.relative), (2, 4, True))
        cmute = self.d.find(h.INPUT, h.PAGE_CONSUMER, h.CONS_MUTE)
        self.assertEqual((cmute.report_id, cmute.bit_offset), (1, 2))
        # Usage 0x07 followed by Usage Page (Button) belongs to the Button page.
        self.assertIsNotNone(self.d.find(h.INPUT, h.PAGE_BUTTON, 0x07))

    def test_vendor_collection_does_not_leak(self):
        # Report 4 mirrors the telephony layout on vendor pages 0xFF30/0xFF40.
        hook = self.d.find(h.INPUT, h.PAGE_TELEPHONY, h.TEL_HOOK_SWITCH)
        self.assertEqual(hook.report_id, 2)
        # ... but the vendor hook (flagged constant, yet live) is found for quirks.
        vhook = self.d.find(h.INPUT, 0xFF30, 0x20)
        self.assertEqual((vhook.report_id, vhook.bit_offset, vhook.constant), (4, 0, True))

    def test_insert_extract_roundtrip(self):
        ring = self.d.find(h.OUTPUT, h.PAGE_LED, h.LED_RING)
        ringer = self.d.find(h.OUTPUT, h.PAGE_TELEPHONY, h.TEL_RINGER)
        buf = bytearray(self.d.report_len(h.OUTPUT, 2))
        h.insert(buf, ring, 1)
        h.insert(buf, ringer, 1)
        self.assertEqual(bytes(buf), b"\x88\x00")
        self.assertEqual(h.extract(bytes(buf), ring), 1)
        h.insert(buf, ring, 0)
        self.assertEqual(bytes(buf), b"\x80\x00")


if __name__ == "__main__":
    unittest.main()
