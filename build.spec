# PyInstaller spec for LTA-project
# Build with: python -m PyInstaller build.spec --noconfirm

import os

block_cipher = None

# __file__ is not defined when PyInstaller execs the spec; use CWD instead
project_dir = os.getcwd()

a = Analysis([
    os.path.join(project_dir, 'app.py'),
],
    pathex=[project_dir],
    binaries=[],
    datas=[
        (os.path.join(project_dir, 'web'), 'web'),
    ],
    hiddenimports=['tkinter', 'webview', 'psutil', 'watchdog.observers', 'watchdog.events'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(pyz,
          a.scripts,
          a.binaries,
          a.zipfiles,
          a.datas,
          name='LTA-Project',
          icon=os.path.join(project_dir, 'Lear.ico'),
          debug=False,
          bootloader_ignore_signals=False,
          strip=False,
          upx=True,
          console=False)
