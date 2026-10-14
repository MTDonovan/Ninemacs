; Compile through build-windows.ps1, which supplies the tested bundle and app version.
#ifndef AppVersion
  #error AppVersion must be provided by build-windows.ps1
#endif
#ifndef BundleDir
  #error BundleDir must be provided by build-windows.ps1
#endif
#ifndef AppUserModelID
  #error AppUserModelID must be provided by build-windows.ps1
#endif

[Setup]
AppId={{B86D5685-FA5E-4B0F-8B53-76C40C7B961B}
AppName=Ninemacs
AppComments=Ninemacs
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\ninemacs
UsePreviousAppDir=yes
UpdateUninstallLogAppName=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
OutputBaseFilename=ninemacs-{#AppVersion}-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\assets\app-icon.ico
UninstallDisplayIcon={app}\ninemacs.exe
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; Flags: unchecked

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; Remove only the old launchers when upgrading the same installed app.
Type: files; Name: "{autoprograms}\Org Machine.lnk"
Type: files; Name: "{autodesktop}\Org Machine.lnk"
Type: files; Name: "{app}\OrgMachine.exe"

[Icons]
Name: "{autoprograms}\Ninemacs"; Filename: "{app}\ninemacs.exe"; WorkingDir: "{app}"; IconFilename: "{app}\ninemacs.exe"; IconIndex: 0; AppUserModelID: "{#AppUserModelID}"
Name: "{autodesktop}\Ninemacs"; Filename: "{app}\ninemacs.exe"; WorkingDir: "{app}"; IconFilename: "{app}\ninemacs.exe"; IconIndex: 0; AppUserModelID: "{#AppUserModelID}"; Tasks: desktopicon

[Run]
Filename: "{app}\ninemacs.exe"; Description: "Launch Ninemacs"; Flags: nowait postinstall skipifsilent
