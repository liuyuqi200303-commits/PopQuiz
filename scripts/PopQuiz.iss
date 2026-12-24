[Setup]
AppId=PopQuiz.Desktop
AppName=PopQuiz
AppVersion=0.2.3
VersionInfoVersion=0.2.3.0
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

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Icons]
Name: "{userdesktop}\PopQuiz"; Filename: "{app}\PopQuiz.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Files]
Source: "..\dist\PopQuiz\*"; DestDir: "{app}"; Excludes: ".data\*"; Flags: ignoreversion recursesubdirs createallsubdirs

[Run]
Filename: "{app}\PopQuiz.exe"; Description: "{cm:LaunchProgram,PopQuiz}"; Flags: nowait postinstall skipifsilent

[Code]
function OpenEvent(Access: Cardinal; Inherit: Boolean; Name: String): THandle;
  external 'OpenEventW@kernel32.dll stdcall';
function SignalExit(Event: THandle): Boolean;
  external 'SetEvent@kernel32.dll stdcall';
function ReleaseHandle(Handle: THandle): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';

function ExitEventName: String;
begin
  Result := Uppercase(ExpandConstant('{app}'));
  StringChangeEx(Result, '%', '%25', True);
  StringChangeEx(Result, '\', '%5C', True);
  Result := 'Local\PopQuiz.Exit.' + Result;
end;

function InitializeUninstall(): Boolean;
var
  Event: THandle;
  Name: String;
  I: Integer;
begin
  Result := True;
  Name := ExitEventName;
  Event := OpenEvent(2, False, Name); { EVENT_MODIFY_STATE }
  if Event = 0 then Exit;
  Result := False;
  try
    if not UninstallSilent then
      if MsgBox('PopQuiz is running. Close it and continue to uninstall?' + #13#10 +
        'Unsaved answers will be lost. Your saved learning data will be kept.',
        mbConfirmation, MB_YESNO) <> IDYES then Exit;
    if not SignalExit(Event) then Exit;
  finally
    ReleaseHandle(Event);
  end;
  { Release our own handle between checks so the last exiting client removes the event. }
  for I := 1 to 150 do begin
    Sleep(100);
    Event := OpenEvent(2, False, Name);
    if Event = 0 then begin
      Result := True;
      Exit;
    end;
    ReleaseHandle(Event);
  end;
  SuppressibleMsgBox('PopQuiz is still closing. Finish any open dialogs and try again.',
    mbError, MB_OK, IDOK);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if Uppercase(ExtractFileDrive(ExpandConstant('{app}'))) = 'C:' then
    Result := 'Choose a writable folder outside drive C: (for example, D:\PopQuiz).';
end;
