"""运行目录解析：源码运行 / PyInstaller 打包运行两种布局共用。

源码运行时，APP_DIR 是项目根目录（subgen/ 的上一级）。
打包成 onedir exe 后，__file__ 指向 PyInstaller 的 _internal 目录，
设置、模型、webui 如果还按 __file__ 找全都会落错位置。此时统一以
**exe 所在目录**作为 APP_DIR，随包带上 webui/、bin/、models/ 即可，
用户看得见、能改 HTML、模型下载也能持久保存（不会因为升级被清掉）。
"""

from __future__ import annotations

import os
import sys


def is_frozen() -> bool:
    """是否运行在 PyInstaller 打包出来的程序里。"""
    return bool(getattr(sys, "frozen", False))


def app_dir() -> str:
    """应用根目录：源码=项目根；打包=exe 所在目录。"""
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def bin_dir() -> str:
    """随包附带的可执行文件目录（ffmpeg / ffprobe）。"""
    return os.path.join(app_dir(), "bin")
