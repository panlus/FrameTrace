; *** FrameTrace Inno Setup 6 Simplified Chinese Messages Override ***

[LangOptions]
LanguageName=简体中文
LanguageID=$0804
LanguageCodePage=936
DialogFontName=Microsoft YaHei UI
DialogFontSize=9
WelcomeFontName=Microsoft YaHei UI
WelcomeFontSize=14

[Messages]
SetupAppTitle=安装 - FrameTrace 帧迹
SetupWindowTitle=安装 - %1
UninstallAppTitle=卸载
UninstallAppFullTitle=卸载 %1

InformationTitle=提示
ConfirmTitle=确认
ErrorTitle=错误

SetupLdrStartupMessage=即将安装 %1，是否继续？
SetupAlreadyRunning=安装向导已在运行中。
SetupAppRunningError=检测到 %1 正在后台运行。%n%n请先右键托盘图标选择「退出帧迹」，然后点击“确定”继续安装，或点击“取消”退出。
UninstallAppRunningError=检测到 %1 正在后台运行。%n%n请先右键托盘图标选择「退出帧迹」，然后点击“确定”继续卸载，或点击“取消”退出。

PrivilegesRequiredOverrideTitle=选择安装模式
PrivilegesRequiredOverrideInstruction=选择安装范围
PrivilegesRequiredOverrideText1=%1 可以为当前电脑所有用户安装（需要管理员权限），或仅为当前账户安装。
PrivilegesRequiredOverrideText2=%1 可以仅为当前账户安装（推荐，数据目录免权限冲突），或为所有用户安装。
PrivilegesRequiredOverrideAllUsers=为所有用户安装(&A)
PrivilegesRequiredOverrideAllUsersRecommended=为所有用户安装（推荐）(&A)
PrivilegesRequiredOverrideCurrentUser=仅为当前用户安装(&M)
PrivilegesRequiredOverrideCurrentUserRecommended=仅为当前用户安装（推荐）(&M)

ExitSetupTitle=退出安装
ExitSetupMessage=安装尚未完成。如果现在退出，程序将不会被安装。%n%n您稍后可以随时重新运行安装程序。%n%n确定要退出安装向导吗？

ButtonBack=< 上一步(&B)
ButtonNext=下一步(&N) >
ButtonInstall=开始安装(&I)
ButtonOK=确定
ButtonCancel=取消
ButtonYes=是(&Y)
ButtonYesToAll=全部选是(&A)
ButtonNo=否(&N)
ButtonNoToAll=全部选否(&O)
ButtonFinish=完成(&F)
ButtonBrowse=浏览(&B)...
ButtonWizardBrowse=浏览(&R)...
ButtonNewFolder=新建文件夹(&M)

ClickNext=点击“下一步”继续，或点击“取消”退出安装。
BrowseDialogTitle=选择安装文件夹
BrowseDialogLabel=请在下方选择目标文件夹，然后点击“确定”。
NewFolderName=新建文件夹

WelcomeLabel1=欢迎使用 [name] 安装向导
WelcomeLabel2=本向导将在您的电脑上安装 [name/ver]。%n%n内置完整免配置 Python 运行时、yt-dlp、FFmpeg 与桌面无黑框托盘启动器，支持 11 大视频平台采集、全库检索与多模型深度视觉研究报告。

WizardSelectDir=选择安装位置
SelectDirDesc=您希望将 [name] 安装到哪个目录？
SelectDirLabel3=安装向导会将 [name] 安装到以下文件夹中（建议安装在非 C:\Program Files 的普通磁盘目录，如默认路径或 D:\FrameTrace，以便直接保存本地资料库与缓存）。
SelectDirBrowseLabel=点击“下一步”继续。如需更改安装位置，请点击“浏览”。
DiskSpaceGBLabel=至少需要 [gb] GB 可用磁盘空间。
DiskSpaceMBLabel=至少需要 [mb] MB 可用磁盘空间。
DirExistsTitle=文件夹已存在
DirExists=文件夹：%n%n%1%n%n已存在。是否仍要安装到该文件夹（已有 data 资料库将被安全保留）？
DirDoesntExistTitle=文件夹不存在
DirDoesntExist=文件夹：%n%n%1%n%n不存在。是否立即创建该文件夹？

WizardSelectTasks=选择附加任务
SelectTasksDesc=请选择安装过程中要执行的附加任务：
SelectTasksLabel2=请勾选安装 [name] 时需要的快捷方式与可选本地 AI 环境初始化项，然后点击“下一步”。

WizardReady=准备安装
ReadyLabel1=安装向导已准备好在您的电脑上安装 [name]。
ReadyLabel2a=点击“开始安装”继续，或点击“上一步”查看并修改安装设置。
ReadyLabel2b=点击“开始安装”继续。
ReadyMemoDir=安装目标目录：
ReadyMemoType=安装类型：
ReadyMemoComponents=已选组件：
ReadyMemoGroup=开始菜单文件夹：
ReadyMemoTasks=附加任务：

WizardPreparing=正在准备安装
PreparingDesc=安装向导正在准备安装 [name]。
WizardInstalling=正在安装
InstallingLabel=正在将 [name] 安装到您的电脑，请稍候...

FinishedHeadingLabel=[name] 安装完成
FinishedLabelNoIcons=[name] 已成功安装在您的电脑上。
FinishedLabel=[name] 已成功安装在您的电脑上。您可以通过桌面或开始菜单快捷方式随时启动帧迹（右下角系统托盘将常驻蓝色 F 图标）。
ClickFinish=点击“完成”退出安装向导。
RunEntryExec=运行 %1

StatusClosingApplications=正在关闭运行中的程序...
StatusCreateDirs=正在创建目录...
StatusExtractFiles=正在释放程序与运行时文件...
StatusCreateIcons=正在创建快捷方式...
StatusSavingUninstall=正在写入卸载注册信息...
StatusRunProgram=正在执行可选环境初始化与收尾工作...
StatusRollback=正在回滚更改...

ConfirmUninstall=确定要从电脑中卸载 %1 吗？%n%n（注：您在安装目录 data\ 下收藏的视频、资料库数据库与研究报告将被安全保留，不会被自动删除。）
UninstallStatusLabel=正在从您的电脑移除 %1 程序文件，请稍候...
UninstalledAll=%1 已成功从您的电脑卸载。
UninstalledMost=%1 程序文件已完成卸载。%n%n您在安装目录下产生的个人资料库（data 文件夹）已为您原样保留，如不再需要可手动删除。
WizardUninstalling=正在卸载
StatusUninstalling=正在卸载 %1...

[CustomMessages]
NameAndVersion=%1 版本 %2
AdditionalIcons=快捷方式选项：
CreateDesktopIcon=创建桌面快捷方式(&D)
UninstallProgram=卸载 %1
LaunchProgram=立即启动 %1
LocalAISection=可选本地 AI 与扩展组件（需联网下载，也可在安装后随时运行 setup-local-ai.cmd）：
InitLocalAITask=就地初始化本地 AI 镜头切分与 Whisper 语音转录环境（自动识别 NVIDIA GPU / CPU）
InitDouyinTask=初始化可选抖音视频解析组件环境（tools\douyin-api）
RunningInitLocalAI=正在就地初始化本地 AI 镜头切分与语音转录环境（自动识别 GPU / CPU）...
RunningInitDouyin=正在初始化可选抖音视频解析环境...
