[Setup]
AppId=PopQuiz.Desktop
AppName=PopQuiz
AppVersion=0.2.1
VersionInfoVersion=0.2.1.0
DefaultDirName=D:\PopQuiz\{username}
UsePreviousAppDir=no
DisableDirPage=no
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

[Files]
Source: "..\dist\PopQuiz\*"; DestDir: "{app}"; Excludes: ".data\*"; Flags: ignoreversion recursesubdirs createallsubdirs

[Run]
Filename: "{app}\PopQuiz.exe"; Description: "{cm:LaunchProgram,PopQuiz}"; Flags: nowait postinstall skipifsilent

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if Uppercase(ExtractFileDrive(ExpandConstant('{app}'))) = 'C:' then
    Result := 'Choose a writable folder outside drive C: (for example, D:\PopQuiz).';
end;
