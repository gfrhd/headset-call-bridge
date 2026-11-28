"""Find Teams for Linux installations and their dbusControl setting.

Teams for Linux ships as .deb/.rpm/AppImage (config in ~/.config), Flatpak
and Snap; each keeps its config.json somewhere else. The bridge only needs
"dbusControl": {"enabled": true} in the config of the variant the user runs.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

FLATPAK_ID = "com.github.IsmaelMartinez.teams_for_linux"
SNAP_NAME = "teams-for-linux"

ENABLED, DISABLED, MISSING, INVALID = "enabled", "disabled", "missing", "invalid"


@dataclass
class Installation:
    variant: str          # native / flatpak / snap
    config: Path
    state: str = MISSING  # enabled / disabled / missing / invalid
    error: str = ""

    @property
    def label(self) -> str:
        return {"native": "Teams for Linux (deb/rpm/AppImage)",
                "flatpak": "Teams for Linux (Flatpak)",
                "snap": "Teams for Linux (Snap)"}[self.variant]


def _home() -> Path:
    return Path(os.environ.get("HOME") or Path.home())


def _native_installed(home: Path) -> bool:
    return (shutil.which("teams-for-linux") is not None
            or Path("/opt/teams-for-linux").is_dir()
            or (home / ".config" / "teams-for-linux").is_dir())


def _flatpak_installed(home: Path) -> bool:
    return any(p.is_dir() for p in (
        Path("/var/lib/flatpak/app") / FLATPAK_ID,
        home / ".local/share/flatpak/app" / FLATPAK_ID))


def _snap_installed(home: Path) -> bool:
    return Path("/snap", SNAP_NAME).is_dir()


def config_path(variant: str, home: Path | None = None) -> Path:
    home = home or _home()
    if variant == "flatpak":
        return home / ".var/app" / FLATPAK_ID / "config/teams-for-linux/config.json"
    if variant == "snap":
        return home / "snap" / SNAP_NAME / "current/.config/teams-for-linux/config.json"
    return home / ".config/teams-for-linux/config.json"


def read_state(path: Path) -> tuple[str, str]:
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return MISSING, ""
    except (OSError, ValueError) as e:
        return INVALID, str(e)
    if not isinstance(cfg, dict):
        return INVALID, "kein JSON-Objekt"
    dc = cfg.get("dbusControl")
    if isinstance(dc, dict) and dc.get("enabled") is True:
        return ENABLED, ""
    return DISABLED, ""


def find_installations(home: Path | None = None) -> list[Installation]:
    home = home or _home()
    found = []
    for variant, installed in (("native", _native_installed),
                               ("flatpak", _flatpak_installed),
                               ("snap", _snap_installed)):
        if installed(home):
            path = config_path(variant, home)
            state, err = read_state(path)
            found.append(Installation(variant, path, state, err))
    return found


def problems(home: Path | None = None) -> list[Installation]:
    return [i for i in find_installations(home) if i.state != ENABLED]


def enable(inst: Installation) -> Path | None:
    """Set dbusControl.enabled=true in inst.config. Returns the backup path
    (None when the file did not exist). Raises ValueError on invalid JSON so
    a hand-edited config is never overwritten."""
    path = inst.config
    backup = None
    if path.exists():
        raw = path.read_text(encoding="utf-8")
        cfg = json.loads(raw)  # ValueError propagates
        if not isinstance(cfg, dict):
            raise ValueError("config.json ist kein JSON-Objekt")
        backup = path.with_name(f"config.json.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        backup.write_text(raw, encoding="utf-8")
    else:
        cfg = {}
        path.parent.mkdir(parents=True, exist_ok=True)
    dc = cfg.get("dbusControl")
    if not isinstance(dc, dict):
        dc = {}
    dc["enabled"] = True
    cfg["dbusControl"] = dc
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
    return backup
