; Solaris Grand Strategy — M2 2035 Playable Windows Installer Script (Inno Setup 6)

#define MyAppName "Solaris Grand Strategy (M2 2035)"
#define MyAppVersion "0.2.0-m2"
#define MyAppPublisher "Solaris Dev"
#define MyAppExeName "SolarisM2.exe"

[Setup]
AppId={{9A31F7D5-6D24-4F69-8C53-3F85C56F23B2}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\SolarisGrandStrategyM2
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=SolarisM2_Setup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\m2_app\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\data\scenario_2035.json"; DestDir: "{app}\data"; Flags: ignoreversion
Source: "..\data\scenario_1957.json"; DestDir: "{app}\data"; Flags: ignoreversion
Source: "..\data\m1_scenario.json"; DestDir: "{app}\data"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
