; Inno Setup script for LTA-project portable installer
; Build with Inno Setup (iscc.exe)

#define AppName "Logs Tracker & Analyzer"
#define AppExe "LTA-Project.exe"
#define AppVersion "2.0"
#define Publisher "B. Reda"

[Setup]
AppName={#AppName}
AppVersion={#AppVersion}
DefaultDirName={autopf64}\LTA Project
DefaultGroupName=LTA Project
OutputBaseFilename=LTA-Project-Setup
OutputDir=Output
Compression=lzma
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64
DisableProgramGroupPage=yes
ChangesAssociations=no
LicenseFile=LICENSE.txt
SetupLogging=yes
SignedUninstaller=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Files]
; Include PyInstaller (one-file) output
Source: "dist\LTA-Project.exe"; DestDir: "{app}"; Flags: ignoreversion
; Include app icon for shortcuts
Source: "Lear.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\Lear.ico"
Name: "{commondesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\Lear.ico"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop icon"; GroupDescription: "Additional icons:"; Flags: unchecked

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent

[Code]
function IsDotNet48Installed(): Boolean;
begin
  Result := RegKeyExists(HKLM, 'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full');
end;

function InitializeSetup(): Boolean;
begin
  if not IsDotNet48Installed() then begin
    MsgBox('Required .NET Framework 4.8+ not found. Please install it and run the setup again.', mbError, MB_OK);
    Result := False;
    exit;
  end;
  Result := True;
end;
