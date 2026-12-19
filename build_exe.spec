# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（onedir）。

设计：
  - 一个 bundle 两个 exe（GUI 无黑框 / CLI 带控制台），共用同一份 _internal
  - webui/ 与 bin/ffmpeg 不进分析阶段，由 build_exe.py 手动拷到 exe 同级；
    这样 HTML 可独立替换（版本号靠 mtime），ffmpeg 也能单独更新
  - 依赖里 CUDA 运行时约 2GB，靠 collect_dynamic_libs 兜底 ctranslate2
"""

import os
from PyInstaller.utils.hooks import collect_dynamic_libs

APP = os.path.abspath(SPECPATH)
DIST = os.path.join(APP, "dist_exe")

# ctranslate2 / av / pillow 的原生 .dll 必须一起带上，否则打包后导入即失败
binaries = []
for mod in ("ctranslate2", "av", "PIL"):
    try:
        binaries += collect_dynamic_libs(mod)
    except Exception:
        pass

block_cipher = None

a = Analysis(
    [os.path.join(APP, "subgen", "launcher.py")],
    pathex=[APP],
    binaries=binaries,
    # faster_whisper 的 VAD 模型是运行时按路径读的 .onnx，不会被静态分析发现；
    # 不打包会导致识别阶段报 NO_SUCHFILE（打包后实测踩到）。
    datas=[
        (os.path.join(APP, ".venv", "Lib", "site-packages", "faster_whisper", "assets", "silero_vad_v6.onnx"),
         os.path.join("faster_whisper", "assets")),
    ],
    # webui/bin/models 由 复制打包资源.py 复制到 bundle 根
    hiddenimports=[
        "subgen.paths", "subgen.gui_main", "subgen.gui", "subgen.cli",
        "subgen.review", "subgen.audio", "subgen.tasks", "subgen.models",
        "subgen.translator", "subgen.engine", "subgen.formats", "subgen.subio",
        "subgen.segmenter", "subgen.resegment", "subgen.reporter",
        "subgen.mediaserve", "subgen.dropbridge", "subgen.waveform",
        "ctranslate2", "faster_whisper", "tokenizers", "sentencepiece", "zhconv",
        "webview", "webview.platforms.edgechromium", "PIL", "av",
        "nvidia", "nvidia.cublas", "nvidia.cudnn", "nvidia.cuda_runtime",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "jupyter", "notebook", "pytest"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# GUI：双击启动，不弹控制台黑框
exe_gui = EXE(
    pyz, a.scripts,
    exclude_binaries=True,
    name="字幕生成",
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
    icon=None,
)

# CLI：保留控制台输出，文件名含「命令行」供 launcher 识别
exe_cli = EXE(
    pyz, a.scripts,
    exclude_binaries=True,
    name="字幕生成-命令行",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)

coll = COLLECT(
    exe_gui, exe_cli,
    a.binaries, a.zipfiles, a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="字幕生成",
)
