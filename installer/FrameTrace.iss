; FrameTrace v1.1.5 Windows Graphical Installer Script (Inno Setup 6)

#ifndef MyAppVersion
  #define MyAppVersion "1.1.5"
#endif
#ifndef SourceStage
  #define SourceStage "..\release\stage\FrameTrace-win64-1.1.5"
#endif
#ifndef ReleaseOutDir
  #define ReleaseOutDir "..\release"
#endif

[Setup]
AppId={{7A9E42F0-8E1C-4B6D-9D82-53F21B9E1110}
AppName=FrameTrace 帧迹
AppVersion={#MyAppVersion}
AppVerName=FrameTrace 帧迹 v{#MyAppVersion}
AppPublisher=Panlus Jing
AppCopyright=Copyright (c) 2026 Panlus Jing
VersionInfoCompany=Panlus Jing
VersionInfoCopyright=Copyright (c) 2026 Panlus Jing
VersionInfoVersion={#MyAppVersion}.0
VersionInfoDescription=FrameTrace 帧迹 安装程序
DefaultDirName={localappdata}\Programs\FrameTrace
DefaultGroupName=FrameTrace 帧迹
DisableDirPage=no
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile={#SourceStage}\assets\frametrace.ico
UninstallDisplayIcon={app}\FrameTrace.exe
UninstallDisplayName=FrameTrace 帧迹
OutputDir={#ReleaseOutDir}
OutputBaseFilename=FrameTrace-Setup-{#MyAppVersion}
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
ChangesEnvironment=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Default.isl,ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "initlocalai"; Description: "{cm:InitLocalAITask}"; GroupDescription: "{cm:LocalAISection}"; Flags: unchecked
Name: "initdouyin"; Description: "{cm:InitDouyinTask}"; GroupDescription: "{cm:LocalAISection}"; Flags: unchecked

[Files]
Source: "{#SourceStage}\frametrace\launcher.py"; DestName: "upgrade-check.py"; Flags: dontcopy
Source: "{#SourceStage}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\FrameTrace 帧迹"; Filename: "{app}\FrameTrace.exe"; WorkingDir: "{app}"; IconFilename: "{app}\assets\frametrace.ico"; Comment: "启动 FrameTrace 帧迹本地视频研究资料库"
Name: "{group}\初始化本地 AI 分析环境"; Filename: "{app}\setup-local-ai.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\assets\frametrace.ico"
Name: "{group}\{cm:UninstallProgram,FrameTrace 帧迹}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\FrameTrace 帧迹"; Filename: "{app}\FrameTrace.exe"; WorkingDir: "{app}"; IconFilename: "{app}\assets\frametrace.ico"; Tasks: desktopicon; Comment: "FrameTrace 帧迹 · 本地视频研究资料库"

[Run]
Filename: "{app}\runtime\python\python.exe"; Parameters: "-B ""{app}\scripts\setup_local_ai.py"" --pause-on-error"; WorkingDir: "{app}"; StatusMsg: "{cm:RunningInitLocalAI}"; Tasks: initlocalai; Flags: runmaximized
Filename: "{app}\runtime\python\python.exe"; Parameters: "-B ""{app}\scripts\setup_local_ai.py"" --douyin-only --pause-on-error"; WorkingDir: "{app}"; StatusMsg: "{cm:RunningInitDouyin}"; Tasks: initdouyin; Flags: runmaximized
Filename: "{app}\FrameTrace.exe"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,FrameTrace 帧迹}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\frametrace\__pycache__"
Type: filesandordirs; Name: "{app}\scripts\__pycache__"
Type: filesandordirs; Name: "{app}\runtime\python\Lib\__pycache__"
Type: filesandordirs; Name: "{app}\tools\analysis\.venv"
Type: filesandordirs; Name: "{app}\tools\douyin-api\.venv"

[Code]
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
    Prompt := '无法确认帧迹已退出。请从系统托盘选择“退出帧迹”，再点击“重试”。关闭窗口不会退出后台服务。';
    if ResultCode = 4 then
      Prompt := '无法写入数据目录，请检查目录和文件权限后重试。';
    Log(Prompt + ' Code=' + IntToStr(ResultCode));
  until SuppressibleMsgBox(Prompt, mbError, MB_RETRYCANCEL, IDCANCEL) <> IDRETRY;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not CheckFrameTraceExit(True) then
    Result := '尚未确认帧迹已安全退出，请退出后重试。';
end;

function InitializeUninstall(): Boolean;
begin
  Result := CheckFrameTraceExit(False);
end;
