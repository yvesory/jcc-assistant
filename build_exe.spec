# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

datas = [
    ("assets/app.ico", "assets"),
    ("assets/logo.png", "assets"),
]
datas += collect_data_files("rapidocr_onnxruntime")

binaries = []
binaries += collect_dynamic_libs("onnxruntime")

hiddenimports = (
    collect_submodules("rapidocr_onnxruntime")
    + collect_submodules("dxcam")
    + [
        "onnxruntime",
        "onnxruntime.capi._pybind_state",
        "comtypes",
        "comtypes.stream",
        "PIL.Image",
        "cv2",
    ]
)

excludes = [
    "matplotlib",
    "scipy",
    "tkinter",
    "pytest",
    "IPython",
    "notebook",
    "torch",
    "torchaudio",
    "torchvision",
    "numba",
    "llvmlite",
    "pandas",
    "pyarrow",
    "sklearn",
    "sentencepiece",
    "transformers",
    "sympy",
]

a = Analysis(
    ["run.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

# 剔除确认未使用的超大 DLL/资源（不播视频、不用 QML/PDF/软件渲染/AVIF）
_DROP_SUBSTRINGS = (
    "opencv_videoio_ffmpeg",
    "opengl32sw.dll",
    "qt6quick",
    "qt6qml",
    "qt6pdf",
    "qt6shadertools",
    "qt6virtualkeyboard",
    "qt6opengl",
    "qt6designer",
    "qt6web",
    "pyside6\\translations\\",
    "pyside6/translations/",
    "pyside6\\qml\\",
    "pyside6/qml/",
    "_avif.cp",
)


def _keep_entry(entry) -> bool:
    name = (entry[0] or "").lower()
    src = (entry[1] or "").lower()
    return not any(tok in name or tok in src for tok in _DROP_SUBSTRINGS)


a.binaries = [e for e in a.binaries if _keep_entry(e)]
a.datas = [e for e in a.datas if _keep_entry(e)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="JCC Assistant",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/app.ico",
    version="version_info.txt",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="JCC Assistant",
)
