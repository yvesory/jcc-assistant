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
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="金铲铲助手",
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
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="金铲铲助手",
)
