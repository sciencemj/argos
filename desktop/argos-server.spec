# PyInstaller spec for the Argos server (desktop app). Built by `make app`:
#   cd backend && uv run --group desktop pyinstaller ../desktop/argos-server.spec
# One folder (onedir): desktop/build/dist/argos-server/{argos-server, _internal/}. The Tauri
# bundle copies the folder to Argos.app/Contents/Resources/argos-server (tauri.conf.json
# bundle.macOS.files) and the shell starts it from there (lib.rs server_program). Nothing
# is unpacked at start, and MLX needs libmlx.dylib and mlx.metallib side by side in mlx/lib.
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
    *collect_submodules("playwright"),
]
datas = [
    (str(BACKEND / "alembic"), "alembic"),
    (str(ROOT / "frontend" / "dist"), "web"),
    *collect_data_files("mcp"),
    *collect_data_files("icalendar"),
    # The sqlite-vec loadable extension (vec0.dylib) sits beside its package.
    *collect_data_files("sqlite_vec"),
    # The agent browser's driver (node and its package), run as a subprocess. The browser
    # itself is downloaded on first use (agent_browser.py).
    *collect_data_files("playwright"),
]
binaries = []

# In-app MLX (runtime.py: mlx_lm chat models, mlx_vlm for LFM3 and pictures; mlx_embed.py:
# mlx_embeddings; mlx_voice.py: mlx_audio). All are imported by name at runtime, so the
# analysis cannot see them; they pick a model's code by its config and transformers
# loads tokenizers lazily.
TRANSFORMERS_MODELS = (
    "auto", "encoder_decoder", "qwen2", "qwen3", "bert", "xlm_roberta", "whisper", "lfm3", "lfm3_vl"
)
HEAVY = ["cv2", "datasets", "pyarrow", "scipy", "pandas", "sklearn", "numba", "gradio"]


def _mlx_vlm_module(name: str) -> bool:
    """mlx-vlm's model code and loader; not its web UI, server or evaluations (its package
    import pulls in convert, export and generate, so those stay)."""
    return not name.startswith(("mlx_vlm.chat_ui", "mlx_vlm.server", "mlx_vlm.evals"))


def _transformers_module(name: str) -> bool:
    if not name.startswith("transformers.models."):
        return not name.startswith(("transformers.commands", "transformers.cli"))
    return name.split(".")[2] in TRANSFORMERS_MODELS


if importlib.util.find_spec("mlx"):
    # mlx.core's extension imports mlx._reprlib_fix (pure Python) while initializing.
    hidden += collect_submodules("mlx")
    # libmlx.dylib (and mlx.metallib below) stay in mlx/lib, where core.so's rpath
    # (@loader_path/lib) and libmlx's metallib lookup expect them.
    binaries += collect_dynamic_libs("mlx")
    datas += collect_data_files("mlx", includes=["lib/*.metallib"])
    dists = ["mlx", "mlx-metal", "transformers", "tokenizers"]
    if importlib.util.find_spec("mlx_lm"):
        hidden += [*collect_submodules("mlx_lm"), *collect_submodules("mlx_lm.models")]
        dists.append("mlx-lm")
    if importlib.util.find_spec("dotori"):  # runtime.py, for a model on the SSD
        hidden += ["dotori.engine", "dotori.lm", "dotori.pictures", "dotori.turbo"]
        # nonstop.dylib, which turbo mode looks for beside its module. As a binary, not as
        # data: PyInstaller then signs it like the others.
        binaries += collect_dynamic_libs("dotori")
    if importlib.util.find_spec("mlx_embeddings"):
        hidden += collect_submodules("mlx_embeddings")
        dists.append("mlx-embeddings")
    if importlib.util.find_spec("mlx_vlm"):  # LFM3 chat models and pictures (runtime.py)
        hidden += collect_submodules("mlx_vlm", filter=_mlx_vlm_module)
        dists.append("mlx-vlm")
    if importlib.util.find_spec("mlx_audio"):
        hidden += collect_submodules("mlx_audio.stt")
        dists.append("mlx-audio")
    if importlib.util.find_spec("transformers"):
        hidden += collect_submodules("transformers", filter=_transformers_module)
    for dist in dists:
        datas += copy_metadata(dist)

a = Analysis(  # noqa: F821
    [str(BACKEND / "src" / "argos" / "desktop.py")],
    pathex=[str(BACKEND / "src")],
    hiddenimports=hidden,
    binaries=binaries,
    datas=datas,
    # Claude Code ships its own CLI inside the SDK (~200 MB); Argos runs the user's
    # installed `claude` instead (agents.py passes cli_path), so leave it out.
    excludes=["tkinter", "pytest", "pyright", "ruff", "torch", "tensorflow", "jax", *HEAVY],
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
