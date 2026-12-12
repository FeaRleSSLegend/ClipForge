# PyInstaller recipe for the ClipForge desktop app.   Run from the repo root:
#   pyinstaller packaging/clipforge.spec --noconfirm
# Output: dist/ClipForge/ClipForge.exe (one folder; the installer packs that folder).
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parent

datas = [
    (str(ROOT / "web"), "web"),
    (str(ROOT / "engine" / "fonts"), "engine/fonts"),
]
binaries = []
hidden = ["server", "engine.appinfo", "engine.telemetry"]

# models, small data files and native libraries that are loaded at run time
for pkg in ("faster_whisper", "mediapipe", "yt_dlp_ejs", "certifi"):
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass
for pkg in ("ctranslate2", "onnxruntime", "mediapipe"):
    try:
        binaries += collect_dynamic_libs(pkg)
    except Exception:
        pass
hidden += collect_submodules("yt_dlp")          # extractors are imported lazily
try:
    hidden += collect_submodules("yt_dlp_ejs")  # YouTube's JS challenge solver (installed by yt-dlp[default])
except Exception:
    pass
hidden += collect_submodules("uvicorn")
hidden += collect_submodules("engine")
hidden += ["multipart", "python_multipart"]

a = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "torch", "tensorflow", "IPython", "jupyter", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="ClipForge",
    icon=str(ROOT / "packaging" / "clipforge.ico") if (ROOT / "packaging" / "clipforge.ico").exists() else None,
    console=False,                # a window app: no black console box
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="ClipForge", upx=False)
