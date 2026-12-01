# PyInstaller spec for the Argos server (PLAN Phase 12). Built by `make app`:
#   cd backend && uv run --group desktop pyinstaller ../desktop/argos-server.spec
# One folder (onedir): desktop/build/dist/argos-server/{argos-server, _internal/}. The Tauri
# bundle copies the folder to Argos.app/Contents/Resources/argos-server (tauri.conf.json
# bundle.macOS.files) and the shell starts it from there (lib.rs server_program). Nothing
# is unpacked at start: a single file would re-extract Python and MLX (~190 MB) every time,
# and MLX needs libmlx.dylib and mlx.metallib side by side in mlx/lib.
# ruff: noqa
import importlib.util
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
    copy_metadata,
)

ROOT = Path(SPECPATH).parent  # noqa: F821 (PyInstaller global)
BACKEND = ROOT / "backend"

hidden = [
    *collect_submodules("argos"),
    *collect_submodules("uvicorn"),
    *collect_submodules("keyring.backends"),
    *collect_submodules("sqlalchemy.dialects.sqlite"),
    "aiosqlite",
]
datas = [
    (str(BACKEND / "alembic"), "alembic"),
    (str(BACKEND / "seed.desktop.toml"), "."),
    (str(ROOT / "frontend" / "dist"), "web"),
    (str(ROOT / "integrations" / "hermes" / "skills"), "integrations/hermes/skills"),
    (str(ROOT / "integrations" / "skills"), "integrations/skills"),
    (str(ROOT / "integrations" / "learningx-extension"), "integrations/learningx-extension"),
    *collect_data_files("mcp"),
    *collect_data_files("icalendar"),
]
binaries = []

# In-app MLX models (local_mlx.py). Argos imports mlx and mlx_lm by name at runtime, so
# the analysis cannot see them; mlx_lm picks a model's code by its config
# (`mlx_lm.models.<type>`) and transformers loads tokenizer classes lazily.
# mlx-vlm (LFM3-1.7B, the backend's optional `lfm3` extra) is left out: it brings
# OpenCV, mlx-audio and datasets, and the catalog says so in the app instead.
TRANSFORMERS_MODELS = ("auto", "qwen2", "qwen3", "qwen3_5", "lfm2")


def _transformers_module(name: str) -> bool:
    if not name.startswith("transformers.models."):
        return not name.startswith(("transformers.commands", "transformers.cli"))
    family = name.split(".")[2]
    return family in TRANSFORMERS_MODELS


if importlib.util.find_spec("mlx") and importlib.util.find_spec("mlx_lm"):
    hidden += [
        # mlx.core's extension imports mlx._reprlib_fix (pure Python) while initializing.
        *collect_submodules("mlx"),
        "mlx_lm",
        "mlx_lm.generate",
        "mlx_lm.utils",
        "mlx_lm.sample_utils",
        "mlx_lm.tokenizer_utils",
        *collect_submodules("mlx_lm.models"),
        *collect_submodules("mlx_lm.tool_parsers"),
        *collect_submodules("transformers", filter=_transformers_module),
    ]
    # libmlx.dylib, libjaccl.dylib (and mlx.metallib below) stay in mlx/lib, where
    # core.so's rpath (@loader_path/lib) and libmlx's metallib lookup expect them.
    binaries += collect_dynamic_libs("mlx")
    datas += collect_data_files("mlx", includes=["lib/*.metallib"])
    for dist in ("mlx", "mlx-metal", "mlx-lm", "transformers", "tokenizers"):
        datas += copy_metadata(dist)

a = Analysis(  # noqa: F821
    [str(BACKEND / "src" / "argos" / "desktop.py")],
    pathex=[str(BACKEND / "src")],
    hiddenimports=hidden,
    binaries=binaries,
    datas=datas,
    # Claude Code ships its own CLI inside the SDK (~200 MB); Argos runs the user's
    # installed `claude` instead (agents.py passes cli_path), so leave it out.
    excludes=["tkinter", "pytest", "pyright", "ruff", "torch", "tensorflow", "jax"],
)
a.datas = [d for d in a.datas if "claude_agent_sdk/_bundled" not in d[0]]
a.binaries = [b for b in a.binaries if "claude_agent_sdk/_bundled" not in b[0]]
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="argos-server",
    console=True,
    upx=False,
    target_arch="arm64",
)
coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    name="argos-server",
    upx=False,
)
