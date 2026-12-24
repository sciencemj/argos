import json
import tomllib
from pathlib import Path
from typing import Any

from argos import __version__

ROOT = Path(__file__).parents[2]


def _toml(path: str) -> dict[str, Any]:
    return tomllib.loads((ROOT / path).read_text())


def _locked(path: str, name: str) -> str:
    return next(p["version"] for p in _toml(path)["package"] if p["name"] == name)


def test_the_app_and_its_server_have_one_version() -> None:
    """`make bump` (part of `make release`) writes all of them."""
    tauri = json.loads((ROOT / "desktop/src-tauri/tauri.conf.json").read_text())
    versions = {
        "tauri.conf.json": tauri["version"],
        "Cargo.toml": _toml("desktop/src-tauri/Cargo.toml")["package"]["version"],
        "Cargo.lock": _locked("desktop/src-tauri/Cargo.lock", "argos-desktop"),
        "pyproject.toml": _toml("backend/pyproject.toml")["project"]["version"],
        "uv.lock": _locked("backend/uv.lock", "argos"),
        "argos.__version__": __version__,
    }
    assert len(set(versions.values())) == 1, versions
