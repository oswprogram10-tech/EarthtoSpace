; EarthtoSpace stable 1.0 CANDIDATE installer script (Inno Setup 6) - installer foundation r1.
;
; This is NOT a release. The version below says "candidate" on purpose: entering a release candidate, turning anything on
; by default and public distribution are not approved. Build it with: build\build_windows.ps1 -Target stable
;
; Player files are never part of the install. Saves, settings, themes and mods live in %APPDATA%\EarthtoSpace
; (game/user_paths.py), outside {app}. This script therefore has no [UninstallDelete] and no [InstallDelete] section:
; uninstalling, upgrading or reinstalling removes or replaces only the files the installer itself placed in {app}.

#define MyAppName "EarthtoSpace"
#define MyAppVersion "1.0.0-candidate.0"
#define MyAppPublisher "Solaris Dev"
#define MyAppExeName "EarthtoSpace.exe"

[Setup]
; Its own AppId. The M1 ({8E92D6B4-...}) and M2 ({9A31F7D5-...}) installers keep theirs unchanged, so this candidate installs
; next to them and never overwrites or uninstalls them. Later candidates of THIS line keep this AppId, which is what lets a
; newer candidate upgrade an older one in place.
AppId={{2B18F75C-6EEE-42F7-B639-B988283F2EF1}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion=1.0.0.0
VersionInfoProductTextVersion={#MyAppVersion}
VersionInfoDescription=EarthtoSpace stable 1.0 candidate installer (not a release)
DefaultDirName={autopf}\EarthtoSpace
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
UsePreviousAppDir=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequiredOverridesAllowed=dialog commandline
OutputDir=..\dist
OutputBaseFilename=EarthtoSpace_Setup_{#MyAppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#MyAppExeName}
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; One source only: the PyInstaller onedir of the stable target. Its data and assets come from the staged, approved, tracked set
; (tools/stage_release_assets.py), and its STAGE_MANIFEST.json travels with it. Build-time Numba cache files (*.nbc, *.nbi) are never packed:
; they hold the builder's absolute paths (tools/audit_release_payload.py refuses a payload that has any; this Excludes is a second guard). No loose copies of data\ or assets\ from the working folder.
Source: "..\dist\stable_app\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "*.nbc,*.nbi"

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
