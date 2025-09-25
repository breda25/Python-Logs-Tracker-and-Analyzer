# Build and package (Windows)

This produces a portable, signed installer that bundles all dependencies.

## 1) Install prerequisites
- Python 3.11 x64
- Visual C++ Build Tools (for watchdog)
- Inno Setup (iscc.exe on PATH)
- Windows SDK (signtool.exe)

## 2) Create venv and install deps
```powershell
python -m venv .venv
. .\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt
```

## 3) Freeze the app
```powershell
pyinstaller build.spec --noconfirm
```
Output: `dist\LTA-Project\LTA-Project.exe`

## 4) Sign the executable (optional but recommended)
Obtain a valid Code Signing Certificate (.pfx). Then:
```powershell
./sign.ps1 -ExecutablePath "dist\LTA-Project\LTA-Project.exe" -PfxPath "C:\certs\codesign.pfx" -PfxPassword "<password>"
```

## 5) Build the installer
```powershell
iscc.exe installer.iss
```
Output: `Output\LTA-Project-Setup.exe`

## 6) Sign the installer
```powershell
./sign.ps1 -ExecutablePath "Output\LTA-Project-Setup.exe" -PfxPath "C:\certs\codesign.pfx" -PfxPassword "<password>"
```

## Notes
- The app stores its SQLite DB under `%LOCALAPPDATA%\LTA-Project\lta_history.sqlite3` when frozen.
- Web assets are bundled and resolved at runtime via `sys._MEIPASS`.
- If SmartScreen warns, verified signature and reputation improve over time. Avoid bundling unknown EXEs.
