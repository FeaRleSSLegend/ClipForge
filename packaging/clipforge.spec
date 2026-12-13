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
# Microsoft's C++ runtime: some packages carry old copies (msvcp140.dll 14.28 from 2020). CTranslate2 is built with
# a newer compiler and crashes ("access violation" on its first mutex) if an old msvcp140.dll is loaded first.
# Always ship the build machine's current copies from System32 instead.
if sys.platform == "win32":
    import os
    sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    runtime = {"msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_atomic_wait.dll",
               "msvcp140_codecvt_ids.dll", "vcruntime140.dll", "vcruntime140_1.dll", "concrt140.dll", "vcomp140.dll"}
    present = {d.lower() for d, *_ in a.binaries if "/" not in d.replace("\\", "/") and d.lower() in runtime}
    keep = [b for b in a.binaries if not (b[0].lower() in runtime and "/" not in b[0].replace("\\", "/"))]
    for name in sorted(present | {"msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll"}):
        src = sys32 / name
        if src.exists():
            keep.append((name, str(src), "BINARY"))
            print(f"[clipforge] using {src}")
        else:
            print(f"[clipforge] WARNING: {src} not found; keeping the bundled copy")
            keep += [b for b in a.binaries if b[0].lower() == name]
    a.binaries = keep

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
