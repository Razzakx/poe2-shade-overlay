; Inno Setup script for PoE2 Shade/Eclipse Overlay
; Build: GitHub Actions (.github/workflows/build.yml) on a v* tag, or
; locally with build-installer.bat (needs Inno Setup 6:
; https://jrsoftware.org/isinfo.php).
; Version: CI passes /DMyAppVersion=x.y.z from the git tag; local
; builds fall back to the default below (keep in sync with
; APP_VERSION in overlay.py).
; Produces dist\PoE2ShadeOverlay-Setup-<version>.exe
; Installs per-user (no admin), Start Menu shortcut, optional desktop
; shortcut, optional start-with-Windows (HKCU Run), uninstaller.
; Existing config.json/templates in the install folder are NOT
; overwritten (only exe/docs are installed; calibration seeds on
; first run from defaults baked into the exe).

#define AppName "PoE2 Shade Overlay"
#ifndef MyAppVersion
  #define MyAppVersion "1.2.4"
#endif
#define AppVersion MyAppVersion
#define AppExe "PoE2ShadeOverlay.exe"

[Setup]
AppId={{8F3A2B41-7C6D-4E5A-9B1F-2D4A6C8E0F11}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Razzakx
AppPublisherURL=https://github.com/Razzakx/poe2-shade-overlay
DefaultDirName={localappdata}\Programs\PoE2ShadeOverlay
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=PoE2ShadeOverlay-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#AppName}
CloseApplications=no
SetupIconFile=overlay.ico
UninstallDisplayIcon={app}\{#AppExe}

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked
Name: "autostart"; Description: "Start with &Windows"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "icon.png"; DestDir: "{app}"; Flags: ignoreversion
Source: "overlay.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "INSTALL.txt"; DestDir: "{app}"; Flags: ignoreversion
; 1.2.2: ship defaults/ next to exe too (auto-hide templates/regions
; must not depend solely on PyInstaller _MEIPASS extraction).
Source: "defaults\*"; DestDir: "{app}\defaults"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; IconFilename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; IconFilename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
; Start with Windows (per-user Run key; also toggleable in Settings).
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "PoE2ShadeOverlay"; ValueData: """{app}\{#AppExe}"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent
