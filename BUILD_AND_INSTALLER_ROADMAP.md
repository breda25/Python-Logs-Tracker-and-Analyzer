# LTA Project — Build & Installer Roadmap

This guide walks you end-to-end from a clean repo to signed EXE and an optional Inno Setup installer. Keep it close to the repo and adjust the variables to match your branding.

## 0) Prerequisites
- Windows 10/11 x64
- Python 3.9–3.12 installed (recommended 3.11)
- VS Code or your editor of choice
- Optional: Inno Setup 6 (ISCC.exe) for creating an installer
- Optional: Windows 10/11 SDK (for `signtool.exe`) if you’ll code-sign

## 1) Clean old outputs
- Remove previous PyInstaller and installer artifacts to avoid stale bundles.
- Folders to remove:
  - `dist/`, `build/`, `Output/`

From PowerShell:

```powershell
Set-Location "C:\Users\Redab\OneDrive\Desktop\LTA project"
if (Test-Path dist) { Remove-Item dist -Recurse -Force }
if (Test-Path build) { Remove-Item build -Recurse -Force }
if (Test-Path Output) { Remove-Item Output -Recurse -Force }
New-Item -ItemType Directory -Path Output | Out-Null
```

## 2) Python environment and dependencies
- Option A: Use the repo’s `.venv` if present
- Option B: Use your global Python

Install dependencies:

```powershell
$py = Join-Path (Resolve-Path .) ".venv/Scripts/python.exe"; if (-Not (Test-Path $py)) { $py = "python" }
& $py -m pip install --upgrade pip
& $py -m pip install -r requirements.txt
```

## 3) Build the EXE with PyInstaller
- The spec file `build.spec` is configured to:
  - Bundle `app.py` and the `web/` assets
  - Create a GUI app named `LTA-Project.exe` (no console)
  - Include required hidden imports

Run:

```powershell
& $py -m PyInstaller build.spec --noconfirm
```

Outputs:
- `dist/LTA-Project.exe`

## 4) (Optional) Code signing the EXE
- Recommended to avoid Windows SmartScreen warnings.
- Use a valid code-signing certificate in PFX format.
- Script: `sign.ps1`

Example:

```powershell
# Update paths and password accordingly
$exe = Resolve-Path "dist/LTA-Project.exe"
$pfx = "C:\path\to\codesign.pfx"
$pwd = "YOUR-PFX-PASSWORD"

# Sign
./sign.ps1 -ExecutablePath $exe -PfxPath $pfx -PfxPassword $pwd
```

Notes:
- Script tries `signtool.exe` first and falls back to `Set-AuthenticodeSignature`.
- Add `-TimestampUrl` if you prefer a different timestamp server.

## 5) Build the installer with Inno Setup
The repo includes `installer.iss`. Customize and build it with ISCC.

### 5.1) Customizing installer text/branding
Open `installer.iss` and tweak:

- At the top macros:
  - `#define AppName "Logs Tracker & Analyzer"`
  - `#define AppExe "LTA-Project.exe"`
  - `#define AppVersion "1.0.0"`
  - `#define Publisher "LTA Project"`
- [Setup] section examples:
  - `DefaultDirName={autopf64}\LTA Project` → change install folder name
  - `DefaultGroupName=LTA Project` → Start Menu folder name
  - `OutputBaseFilename=LTA-Project-Setup` → installer filename
  - `LicenseFile=LICENSE.txt` → set your EULA path
  - To localize text, add more languages in [Languages] or use custom `.isl` files
- [Icons] section: change Start Menu/desktop names
- [Tasks] section: text for optional tasks (desktop icon)
- [Run] section: post-install run description

Advanced customizations:
- Wizard images: use `WizardImageFile` / `WizardSmallImageFile`
- Custom messages: define `CustomMessages` and use in UI
- Additional files: add more [Files] entries
- Uninstall messages: tune via messages files or code section

### 5.2) Build the installer (ISCC)

```powershell
# Common locations; otherwise ensure ISCC.exe is in PATH
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer.iss
# or
& "C:\Program Files\Inno Setup 6\ISCC.exe" installer.iss
# or
& "C:\Users\Redab\AppData\Local\Programs\Inno Setup 6\ISCC.exe" installer.iss
```

Output:
- `Output/LTA-Project-Setup.exe`

## 6) (Optional) Sign the installer
If you sign the EXE, also sign the generated installer:

```powershell
$setup = Resolve-Path "Output/LTA-Project-Setup.exe"
./sign.ps1 -ExecutablePath $setup -PfxPath $pfx -PfxPassword $pwd
```

## 7) Smoke test checklist
- Launch `dist/LTA-Project.exe`: app opens and UI functions
- Preview modal renders; filters/search work; close dialog with Do Not Show Again
- Database clear resets file to 0 bytes
- History list and stats render correctly
- Installer: install, launch from Start Menu and desktop
- Uninstall: removes files and shortcuts

## 8) CI/CD (optional)
- Add a GitHub Actions workflow to build and upload artifacts on tag push
- Matrix for Python versions if needed
- Use `actions/setup-python`, `pip install -r requirements.txt`, `pyinstaller build.spec`
- Cache pip deps for speedup
- For signing in CI, use secure secrets for PFX and password

## 9) Troubleshooting
- Missing web assets → ensure `web/` is included in `build.spec`
- Antivirus interference → whitelist project folder
- SmartScreen → sign binaries or publish via trusted channels
- ISCC not found → install Inno Setup 6, add ISCC.exe to PATH
- Crashes on startup → run console build (`console=True` in spec) to see logs

---

Happy shipping!
