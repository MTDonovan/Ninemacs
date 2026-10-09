; Compile through build.ps1, which supplies the tested bundle and app version.
#ifndef AppVersion
  #error AppVersion must be provided by build.ps1
#endif
#ifndef BundleDir
  #error BundleDir must be provided by build.ps1
#endif

[Setup]
AppId={{B86D5685-FA5E-4B0F-8B53-76C40C7B961B}
AppName=Org Machine
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\OrgMachine
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
OutputBaseFilename=OrgMachine-{#AppVersion}-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\OrgMachine.exe
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; Flags: unchecked

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Org Machine"; Filename: "{app}\OrgMachine.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\Org Machine"; Filename: "{app}\OrgMachine.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\OrgMachine.exe"; Description: "Launch Org Machine"; Flags: nowait postinstall skipifsilent
