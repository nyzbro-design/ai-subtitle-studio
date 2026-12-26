#ifndef DistDir
  #define DistDir "dist"
#endif
; Inno Setup Script - AI Subtitle Studio
; Produces ONE single protected Windows installer: Release\AI_Subtitle_Studio_Setup.exe
; User data stays safely in %LOCALAPPDATA%\AI Subtitle Studio\ across upgrades & uninstalls.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

#define AppName "AI Subtitle Studio"
#define AppPublisher "AI Subtitle Studio"
#define AppExeName "AI Subtitle Studio.exe"

[Setup]
AppId={{8F6E3D2C-9A4B-4E12-B7C5-1D2E3F4A5B6C}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=Release
OutputBaseFilename=AI Subtitle Studio
SetupIconFile=static\app_icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
CloseApplications=yes
RestartApplications=yes
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#DistDir}\AI Subtitle Studio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
