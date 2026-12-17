; Instalador de ChiquiSeek (el ejecutable interno sigue llamándose tgshare.exe) (Inno Setup 6). Lo invoca build.ps1 con /DAppVersion, /DSourceDir y /DOutputDir.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\tgshare"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\dist"
#endif

[Setup]
AppId={{6C1B0D52-7B5E-4E0B-9E64-7C7E6D3F2A10}
AppName=ChiquiSeek
AppVersion={#AppVersion}
AppPublisher=ChiquiSeek
DefaultDirName={autopf}\ChiquiSeek
DefaultGroupName=ChiquiSeek
UninstallDisplayIcon={app}\tgshare.exe
SetupIconFile=..\icon.ico
OutputDir={#OutputDir}
OutputBaseFilename=ChiquiSeek-setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
WizardStyle=modern

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear un icono en el escritorio"; GroupDescription: "Iconos:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\ChiquiSeek"; Filename: "{app}\tgshare.exe"
Name: "{autodesktop}\ChiquiSeek"; Filename: "{app}\tgshare.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\tgshare.exe"; Description: "Abrir ChiquiSeek"; Flags: nowait postinstall skipifsilent

; Los datos del usuario (%LOCALAPPDATA%\tgshare: sesión de Telegram, índice, descargas) NO se borran al desinstalar.
