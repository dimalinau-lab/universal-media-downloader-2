# -*- mode: python ; coding: utf-8 -*-
import os
import sys
from PyInstaller.utils.hooks import collect_all

BASE_DIR = os.path.abspath(SPECPATH) if 'SPECPATH' in locals() else os.path.abspath('.')

datas = [
    (os.path.join(BASE_DIR, 'app'), 'app'),
    (os.path.join(BASE_DIR, 'assets'), 'assets'),
]
binaries = []
hiddenimports = [
    'bs4',
    'selenium',
    'selenium.webdriver.edge.webdriver',
    'selenium.webdriver.edge.service',
    'selenium.webdriver.edge.options',
    'requests',
    'yt_dlp',
    'PyQt6',
    'telebot',
    'curl_cffi',
    'playwright',
    'playwright.sync_api',
    'orjson',
]

try:
    from playwright._impl.__pyinstaller import get_hook_dirs
    playwright_hooks = get_hook_dirs()
except Exception:
    playwright_hooks = []

for pkg in ['qfluentwidgets', 'yt_dlp', 'selenium', 'telebot', 'curl_cffi', 'playwright']:
    tmp_ret = collect_all(pkg)
    datas += tmp_ret[0]
    binaries += tmp_ret[1]
    hiddenimports += tmp_ret[2]

a = Analysis(
    [os.path.join(BASE_DIR, 'main.py')],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=playwright_hooks,
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', '_tkinter', 'tcl', 'matplotlib', 'numpy', 'scipy', 'pandas', 'PyQt5', 'pytest', 'unittest', 'pydoc'],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Windows3.3.UMD',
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
    icon=[os.path.join(BASE_DIR, 'assets', 'icon.ico')],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Windows3.3.UMD',
)
