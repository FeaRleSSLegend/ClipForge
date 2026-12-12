; Inno Setup script for the ClipForge Windows installer.  build_windows.bat compiles it.
; Installs per user (no admin prompt) into %LOCALAPPDATA%\Programs\ClipForge.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6A3C2B1E-7F4D-4C1A-9E2B-C11F0F0E5A77}
AppName=ClipForge
AppVersion={#AppVersion}
AppPublisher=FeaRleSSLegend
AppPublisherURL=https://github.com/FeaRleSSLegend/ClipForge
DefaultDirName={localappdata}\Programs\ClipForge
DefaultGroupName=ClipForge
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=ClipForge-Setup-{#AppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
UninstallDisplayIcon={app}\ClipForge.exe
#if FileExists("clipforge.ico")
SetupIconFile=clipforge.ico
#endif

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\ClipForge\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\ClipForge"; Filename: "{app}\ClipForge.exe"
Name: "{userdesktop}\ClipForge"; Filename: "{app}\ClipForge.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ClipForge.exe"; Description: "Open ClipForge now"; Flags: nowait postinstall skipifsilent

; Projects, settings and the GPU pack live in %LOCALAPPDATA%\ClipForge and are kept on uninstall,
; so reinstalling or updating never loses work.
