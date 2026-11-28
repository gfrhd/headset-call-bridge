import json
import tempfile
import unittest
from pathlib import Path

from headset_call_bridge.softphone import teams_config as tc


class TeamsConfigTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def inst(self, variant="native"):
        return tc.Installation(variant, tc.config_path(variant, self.home))

    def write(self, variant, data):
        p = tc.config_path(variant, self.home)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(data if isinstance(data, str) else json.dumps(data))
        return p

    def test_paths(self):
        self.assertTrue(str(tc.config_path("native", self.home)).endswith(
            ".config/teams-for-linux/config.json"))
        self.assertIn(".var/app/com.github.IsmaelMartinez.teams_for_linux/config/",
                      str(tc.config_path("flatpak", self.home)))
        self.assertIn("snap/teams-for-linux/current/.config/",
                      str(tc.config_path("snap", self.home)))

    def test_states(self):
        p = tc.config_path("native", self.home)
        self.assertEqual(tc.read_state(p)[0], tc.MISSING)
        self.write("native", {"tray": {}})
        self.assertEqual(tc.read_state(p)[0], tc.DISABLED)
        self.write("native", {"dbusControl": {"enabled": "yes"}})
        self.assertEqual(tc.read_state(p)[0], tc.DISABLED)
        self.write("native", {"dbusControl": {"enabled": True}})
        self.assertEqual(tc.read_state(p)[0], tc.ENABLED)
        self.write("native", "{kaputt")
        self.assertEqual(tc.read_state(p)[0], tc.INVALID)

    def test_enable_keeps_other_settings_and_backs_up(self):
        p = self.write("native", {"tray": {"icon": "x.png"},
                                  "dbusControl": {"busName": "custom"}})
        backup = tc.enable(self.inst())
        cfg = json.loads(p.read_text())
        self.assertEqual(cfg["tray"], {"icon": "x.png"})
        self.assertEqual(cfg["dbusControl"], {"busName": "custom", "enabled": True})
        self.assertTrue(backup.exists())
        self.assertIn('"busName": "custom"', backup.read_text())

    def test_enable_creates_missing_file(self):
        backup = tc.enable(self.inst("flatpak"))
        self.assertIsNone(backup)
        p = tc.config_path("flatpak", self.home)
        self.assertEqual(json.loads(p.read_text()), {"dbusControl": {"enabled": True}})

    def test_enable_refuses_invalid_json(self):
        p = self.write("native", "{kaputt")
        with self.assertRaises(ValueError):
            tc.enable(self.inst())
        self.assertEqual(p.read_text(), "{kaputt")


if __name__ == "__main__":
    unittest.main()
