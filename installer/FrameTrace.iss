; FrameTrace v1.2.1 Windows Graphical Installer Script (Inno Setup 6)

#ifndef MyAppVersion
  #define MyAppVersion "1.2.1"
#endif
#ifndef SourceStage
  #define SourceStage "..\release\stage\FrameTrace-win64-1.2.1"
#endif
#ifndef ReleaseOutDir
  #define ReleaseOutDir "..\release"
#endif

[Setup]
AppId={{7A9E42F0-8E1C-4B6D-9D82-53F21B9E1110}
AppName={cm:ProductName}
AppVersion={#MyAppVersion}
AppVerName={cm:ProductName} v{#MyAppVersion}
AppPublisher=Panlus Jing
AppCopyright=Copyright (c) 2026 Panlus Jing
VersionInfoCompany=Panlus Jing
VersionInfoCopyright=Copyright (c) 2026 Panlus Jing
VersionInfoVersion={#MyAppVersion}.0
VersionInfoProductName=FrameTrace
VersionInfoDescription=FrameTrace Setup
DefaultDirName={localappdata}\Programs\FrameTrace
DefaultGroupName={cm:ProductName}
UsePreviousGroup=no
DisableDirPage=no
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile={#SourceStage}\assets\frametrace.ico
UninstallDisplayIcon={app}\FrameTrace.exe
UninstallDisplayName={cm:ProductName}
OutputDir={#ReleaseOutDir}
OutputBaseFilename=FrameTrace-Setup-{#MyAppVersion}
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
ChangesEnvironment=no
LanguageDetectionMethod=uilanguage
UsePreviousLanguage=no
ShowLanguageDialog=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "chinesesimplified"; MessagesFile: "compiler:Default.isl,ChineseSimplified.isl"
; Inno excludes Simplified Chinese for Traditional Chinese UI locales.
; Route both Windows language families to the same Simplified Chinese text.
Name: "chinesehant"; MessagesFile: "compiler:Default.isl,ChineseSimplified.isl"

[LangOptions]
chinesehant.LanguageID=$0404
chinesehant.LanguageName=中文（繁體系統，使用簡體）

[Messages]
english.SelectLanguageLabel=Choose the language for setup and uninstallation.
english.SelectDirLabel3=Choose a folder you can write to. FrameTrace stores your library in the data folder inside it.
english.DirExists=The folder already exists.%n%n%1%n%nInstall here and keep your existing data folder?
english.RetryCancelRetry=&Retry
english.ConfirmUninstall=Uninstall %1?%n%nYour videos, library database and reports will remain in the data folder.
english.UninstalledAll=%1 has been uninstalled. Your data folder has been kept.
english.UninstalledMost=%1 has been uninstalled. Some files could not be removed. Your data folder has been kept.

[CustomMessages]
english.ProductName=FrameTrace
english.AppComment=Open your FrameTrace video research library
english.InitLocalAIShortcut=Set up local AI
english.LocalAISection=Optional local AI tools (internet connection required)
english.InitLocalAITask=Set up shot detection and Whisper transcription now
english.RunningInitLocalAI=Setting up local AI for shot detection and transcription...
english.SetupLanguage=en
english.ExitPrompt=FrameTrace may still be running. Quit FrameTrace from the system tray, then click Retry. Closing the window leaves the service running.
english.DataWriteError=Cannot write to the data folder. Check folder and file permissions, then click Retry.
english.ExitRequired=Quit FrameTrace before trying again.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "initlocalai"; Description: "{cm:InitLocalAITask}"; GroupDescription: "{cm:LocalAISection}"; Flags: unchecked

[Files]
Source: "{#SourceStage}\frametrace\launcher.py"; DestName: "upgrade-check.py"; Flags: dontcopy
Source: "{#SourceStage}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{cm:ProductName}"; Filename: "{app}\FrameTrace.exe"; WorkingDir: "{app}"; IconFilename: "{app}\assets\frametrace.ico"; Comment: "{cm:AppComment}"
Name: "{group}\{cm:InitLocalAIShortcut}"; Filename: "{app}\setup-local-ai.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\assets\frametrace.ico"
Name: "{group}\{cm:UninstallProgram,{cm:ProductName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{cm:ProductName}"; Filename: "{app}\FrameTrace.exe"; WorkingDir: "{app}"; IconFilename: "{app}\assets\frametrace.ico"; Tasks: desktopicon; Comment: "{cm:AppComment}"

[Run]
Filename: "{app}\runtime\python\python.exe"; Parameters: "-X utf8 -B ""{app}\scripts\setup_local_ai.py"" --pause-on-error --language {cm:SetupLanguage}"; WorkingDir: "{app}"; StatusMsg: "{cm:RunningInitLocalAI}"; Tasks: initlocalai; Flags: runmaximized
Filename: "{app}\FrameTrace.exe"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,{cm:ProductName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\frametrace\__pycache__"
Type: filesandordirs; Name: "{app}\scripts\__pycache__"
Type: filesandordirs; Name: "{app}\runtime\python\Lib\__pycache__"
Type: filesandordirs; Name: "{app}\tools\analysis\.venv"
Type: filesandordirs; Name: "{app}\tools\douyin-api\.venv"

[Code]
procedure RemoveOldLink(const LinkPath, Target: String; RemoveEmptyGroup: Boolean);
var
  Shell, Shortcut: Variant;
begin
  if not FileExists(LinkPath) then Exit;
  try
    Shell := CreateOleObject('WScript.Shell');
    Shortcut := Shell.CreateShortcut(LinkPath);
    if CompareText(Shortcut.TargetPath, Target) <> 0 then Exit;
    if not DeleteFile(LinkPath) then
      Log('Could not remove shortcut: ' + LinkPath)
    else if RemoveEmptyGroup then
      RemoveDir(ExtractFileDir(LinkPath));
  except
    Log('Could not inspect shortcut: ' + LinkPath);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  OldName, OldAI, OldUninstall, OldGroup, Desktop, AppExe: String;
begin
  { Only remove links to this installation after a successful upgrade. }
  if CurStep <> ssPostInstall then Exit;
  if ActiveLanguage = 'english' then
  begin
    OldName := 'FrameTrace 帧迹';
    OldAI := '初始化本地 AI 分析环境';
    OldUninstall := '卸载 FrameTrace 帧迹';
  end
  else
  begin
    OldName := 'FrameTrace';
    OldAI := 'Set up local AI';
    OldUninstall := 'Uninstall FrameTrace';
  end;
  OldGroup := ExpandConstant('{autoprograms}\') + OldName;
  Desktop := ExpandConstant('{autodesktop}\');
  AppExe := ExpandConstant('{app}\FrameTrace.exe');
  RemoveOldLink(OldGroup + '\' + OldName + '.lnk', AppExe, True);
  RemoveOldLink(OldGroup + '\' + OldAI + '.lnk', ExpandConstant('{app}\setup-local-ai.cmd'), True);
  RemoveOldLink(OldGroup + '\' + OldUninstall + '.lnk', ExpandConstant('{uninstallexe}'), True);
  RemoveOldLink(Desktop + OldName + '.lnk', AppExe, False);
  if not WizardIsTaskSelected('desktopicon') then
    RemoveOldLink(Desktop + CustomMessage('ProductName') + '.lnk', AppExe, False);
end;

function CheckFrameTraceExit(Installing: Boolean): Boolean;
var
  PyExe, DataDir, Helper, Prompt: String;
  ResultCode: Integer;
begin
  Result := True;
  PyExe := ExpandConstant('{app}\runtime\python\pythonw.exe');
  DataDir := ExpandConstant('{app}\data');
  if not DirExists(DataDir) then Exit;
  if not FileExists(PyExe) and not FileExists(ExpandConstant('{app}\FrameTrace.exe')) then Exit;
  if Installing then
  begin
    Helper := ExpandConstant('{tmp}\upgrade-check.py');
    if not FileExists(Helper) then ExtractTemporaryFile('upgrade-check.py');
  end
  else
    Helper := ExpandConstant('{app}\frametrace\launcher.py');
  Result := False;
  repeat
    ResultCode := -1;
    if FileExists(PyExe) and FileExists(Helper) and
       Exec(PyExe, '-I -B "' + Helper + '" --stop --data-dir "' + DataDir + '"',
            ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    begin
      if ResultCode = 0 then
      begin
        Result := True;
        Exit;
      end;
    end;
    Prompt := CustomMessage('ExitPrompt');
    if ResultCode = 4 then
      Prompt := CustomMessage('DataWriteError');
    Log(Prompt + ' Code=' + IntToStr(ResultCode));
  until SuppressibleTaskDialogMsgBox(CustomMessage('ProductName'), Prompt, mbError,
    MB_RETRYCANCEL, [SetupMessage(msgRetryCancelRetry), SetupMessage(msgRetryCancelCancel)],
    0, IDCANCEL) <> IDRETRY;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not CheckFrameTraceExit(True) then
    Result := CustomMessage('ExitRequired');
end;

function InitializeUninstall(): Boolean;
begin
  Result := CheckFrameTraceExit(False);
end;
