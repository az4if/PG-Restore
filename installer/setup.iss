; Inno Setup script: packs dist\PG Restore\ + pgsql\bin\ into one Setup.exe
; Build with build_setup.bat (it passes /DMyAppVersion=...), or open this file in Inno Setup.

#ifndef MyAppVersion
  #define MyAppVersion "2.0.1"
#endif
#define MyAppName "PG Restore"
#define MyAppExe "PG Restore.exe"

[Setup]
; keep this GUID forever: it lets a newer Setup.exe upgrade an installed copy in place
AppId={{B6D2A1F4-6C0E-4E55-9F57-3C8A5D1E7A42}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=AziF
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
; per-user install by default (no admin prompt); the wizard offers "all users" as an option
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\installer_output
OutputBaseFilename=PG-Restore-Setup
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\{#MyAppExe}
WizardStyle=modern
WizardImageFile=..\assets\installer\wizard_164.bmp,..\assets\installer\wizard_246.bmp,..\assets\installer\wizard_328.bmp
WizardSmallImageFile=..\assets\installer\wizard_small_55.bmp,..\assets\installer\wizard_small_83.bmp,..\assets\installer\wizard_small_110.bmp
Compression=lzma2/ultra64
SolidCompression=yes
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#MyAppVersion}
VersionInfoProductName={#MyAppName}
VersionInfoDescription={#MyAppName} Setup

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\PG Restore\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; PostgreSQL client tools (psql, pg_restore, pg_dump + their DLLs). Unrelated pgAdmin/ECPG DLLs are left out.
Source: "..\pgsql\bin\*"; DestDir: "{app}\pgsql\bin"; Excludes: "wx*.dll,testplug.dll,libecpg*.dll,libpgtypes.dll,*.txt"; Flags: ignoreversion
Source: "..\pgsql\share\*"; DestDir: "{app}\pgsql\share"; Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
