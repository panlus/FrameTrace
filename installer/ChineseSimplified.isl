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
SelectLanguageTitle=选择安装语言
SelectLanguageLabel=请选择安装和卸载时使用的语言。

SetupLdrStartupMessage=即将安装 %1，是否继续？
LdrCannotCreateTemp=无法创建临时文件，安装已中止
LdrCannotExecTemp=无法运行临时文件夹中的文件，安装已中止
LastErrorMessage=%1。%n%n错误 %2，%3
SetupFileMissing=安装目录中缺少文件「%1」，请重新下载安装包。
SetupFileCorrupt=安装文件已损坏，请重新下载安装包。
SetupFileCorruptOrWrongVer=安装文件已损坏或版本不兼容，请重新下载安装包。
InvalidParameter=无效的命令行参数。%n%n%1
SetupAlreadyRunning=安装向导已在运行中。
WindowsVersionNotSupported=不支持当前 Windows 版本。
OnlyOnTheseArchitectures=此程序只能安装在以下处理器架构的 Windows 上。%n%n%1
AdminPrivilegesRequired=需要管理员权限才能继续安装。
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
CannotInstallToNetworkDrive=不能安装到网络驱动器。
CannotInstallToUNCPath=不能安装到 UNC 路径。
InvalidPath=请输入带盘符的完整路径（如 D:\FrameTrace）或 UNC 路径（如 \\server\share）。
InvalidDrive=选择的驱动器或共享目录不存在或无法访问，请选择其他位置。
DiskSpaceWarningTitle=磁盘空间不足
DiskSpaceWarning=安装需要 %1 KB 可用空间，当前磁盘仅剩 %2 KB。%n%n仍要继续吗？
DirNameTooLong=文件夹名称或路径过长。
InvalidDirName=文件夹名称无效。
BadDirName32=文件夹名称不能包含以下字符。%n%n%1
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
PreviousInstallNotCompleted=之前的安装或卸载尚未完成。请重启电脑后重新运行 [name] 安装程序。
CannotContinue=无法继续安装，请点击「取消」退出。
ApplicationsFound=以下程序正在使用需要更新的文件，建议允许安装向导自动关闭这些程序。
ApplicationsFound2=以下程序正在使用需要更新的文件。建议允许安装向导自动关闭这些程序，安装完成后将尝试重新启动它们。
CloseApplications=自动关闭这些程序(&A)
DontCloseApplications=不关闭这些程序(&D)
ErrorCloseApplications=部分程序无法自动关闭。请手动退出正在使用这些文件的程序再继续。
PrepareToInstallNeedsRestart=请重启电脑后重新运行 [name] 安装程序。%n%n现在重启吗？
AbortRetryIgnoreSelectAction=请选择操作
AbortRetryIgnoreRetry=重试(&R)
AbortRetryIgnoreIgnore=忽略错误并继续(&I)
AbortRetryIgnoreCancel=取消安装
RetryCancelSelectAction=请选择操作
RetryCancelRetry=重试(&R)
RetryCancelCancel=取消
SetupAborted=安装未完成。%n%n请解决问题后重新运行安装程序。
ErrorInternal2=内部错误 %1
ErrorFunctionFailedNoCode=%1 失败
ErrorFunctionFailed=%1 失败，错误代码 %2
ErrorFunctionFailedWithMessage=%1 失败，错误代码 %2。%n%3
ErrorExecutingProgram=无法运行文件 %1
ErrorRegOpenKey=无法打开注册表项 %1\%2
ErrorRegCreateKey=无法创建注册表项 %1\%2
ErrorRegWriteKey=无法写入注册表项 %1\%2
ErrorCreatingDir=无法创建文件夹「%1」
ErrorCreatingTemp=无法在目标文件夹中创建文件
ErrorReplacingExistingFile=无法替换已有文件
ErrorReadingExistingDest=无法读取已有文件
ErrorCopying=无法复制文件
ErrorChangingAttr=无法更改已有文件的属性
ErrorReadingSource=无法读取源文件
ErrorRenamingTemp=无法重命名目标文件夹中的临时文件
ErrorRestartingComputer=无法自动重启电脑，请手动重启。
SourceIsCorrupted=源文件已损坏
SourceDoesntExist=找不到源文件「%1」
ExistingFileReadOnly2=已有文件为只读，无法替换。
ExistingFileReadOnlyRetry=移除只读属性并重试(&R)
ExistingFileReadOnlyKeepExisting=保留已有文件(&K)
FileAbortRetryIgnoreSkipNotRecommended=跳过此文件（不推荐）(&S)
FileAbortRetryIgnoreIgnoreNotRecommended=忽略错误并继续（不推荐）(&I)
WizardInstalling=正在安装
InstallingLabel=正在将 [name] 安装到您的电脑，请稍候...

FinishedHeadingLabel=[name] 安装完成
FinishedLabelNoIcons=[name] 已成功安装在您的电脑上。
FinishedLabel=[name] 已成功安装在您的电脑上。您可以通过桌面或开始菜单快捷方式随时启动帧迹（右下角系统托盘将常驻蓝色 F 图标）。
ClickFinish=点击“完成”退出安装向导。
FinishedRestartLabel=需要重启电脑才能完成 [name] 的安装。现在重启吗？
FinishedRestartMessage=需要重启电脑才能完成 [name] 的安装。%n%n现在重启吗？
YesRadio=立即重启(&Y)
NoRadio=稍后重启(&N)
RunEntryExec=运行 %1

StatusClosingApplications=正在关闭运行中的程序...
StatusRestartingApplications=正在重新启动程序...
StatusCreateDirs=正在创建目录...
StatusExtractFiles=正在释放程序与运行时文件...
StatusCreateIcons=正在创建快捷方式...
StatusSavingUninstall=正在写入卸载注册信息...
StatusRunProgram=正在执行可选环境初始化与收尾工作...
StatusRollback=正在回滚更改...

UninstallDisplayNameMark32Bit=32 位
UninstallDisplayNameMark64Bit=64 位
UninstallDisplayNameMarkAllUsers=所有用户
UninstallDisplayNameMarkCurrentUser=当前用户
UninstallNotFound=找不到文件「%1」，无法卸载。
UninstallOpenError=无法打开文件「%1」，无法卸载。
UninstallUnsupportedVer=当前卸载程序无法识别日志「%1」的格式，无法卸载。
UninstallUnknownEntry=卸载日志中存在未知条目（%1）。
OnlyAdminCanUninstall=需要管理员权限才能卸载。
UninstallOnlyOnWin64=只能在 64 位 Windows 中卸载。
UninstallDataCorrupted=文件「%1」已损坏，无法卸载。
ConfirmUninstall=确定要卸载 %1 吗？%n%n安装目录 data 文件夹中的视频、资料库数据库与研究报告将保留。
UninstallStatusLabel=正在从您的电脑移除 %1 程序文件，请稍候...
UninstalledAll=已卸载 %1。已保留 data 文件夹。
UninstalledMost=已卸载 %1。部分文件无法移除。已保留 data 文件夹。
UninstalledAndNeedsRestart=需要重启电脑才能完成 %1 的卸载。%n%n现在重启吗？
WizardUninstalling=正在卸载
StatusUninstalling=正在卸载 %1...
ShutdownBlockReasonInstallingApp=正在安装 %1。
ShutdownBlockReasonUninstallingApp=正在卸载 %1。

[CustomMessages]
NameAndVersion=%1 版本 %2
AdditionalIcons=快捷方式选项：
CreateDesktopIcon=创建桌面快捷方式(&D)
UninstallProgram=卸载 %1
LaunchProgram=立即启动 %1
ProductName=FrameTrace 帧迹
AppComment=打开 FrameTrace 帧迹本地视频研究资料库
InitLocalAIShortcut=初始化本地 AI 分析环境
LocalAISection=可选的本地 AI 工具（需联网下载）
InitLocalAITask=立即初始化镜头切分与 Whisper 语音转录环境
RunningInitLocalAI=正在初始化本地 AI 镜头切分与语音转录环境...
SetupLanguage=zh
ExitPrompt=无法确认帧迹已退出。请从系统托盘选择「退出帧迹」，再点击「重试」。关闭窗口不会退出后台服务。
DataWriteError=无法写入数据目录，请检查目录和文件权限后点击「重试」。
ExitRequired=尚未确认帧迹已安全退出，请退出后重试。
