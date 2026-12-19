[Setup]
AppId=PopQuiz.Desktop
AppName=PopQuiz
AppVersion=0.2.0
VersionInfoVersion=0.2.0.0
DefaultDirName={localappdata}\Programs\PopQuiz
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=PopQuiz-Setup
SetupIconFile=..\desktop\popquiz.ico
UninstallDisplayIcon={app}\PopQuiz.exe
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
Source: "..\dist\PopQuiz\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\PopQuiz\PopQuiz"; Filename: "{app}\PopQuiz.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\PopQuiz"; Filename: "{app}\PopQuiz.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\PopQuiz.exe"; Description: "{cm:LaunchProgram,PopQuiz}"; Flags: nowait postinstall skipifsilent
