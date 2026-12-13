; 知问 KnowAsk 安装程序
; 设计原则：给不懂电脑的人用——默认装 D 盘、界面全中文、只有 4 步、装完直接打开。

#define AppName "知问"
#define AppNameEn "KnowAsk"
#define AppVer "0.6.22"
#define BuildDir "..\dist\KnowAsk"

[Setup]
AppId={{7B4E1C9A-3F26-4B58-9D71-2A6C0E5B8D34}
AppName={#AppName}
AppVersion={#AppVer}
AppVerName={#AppName} {#AppVer}
AppPublisher=KnowAsk
AppPublisherURL=https://github.com/
AppSupportURL=https://github.com/
DefaultDirName=D:\KnowAsk
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; 每次都让用户看到"装在哪"：默认 auto 会在升级时悄悄隐藏这一页
DisableDirPage=no
DisableReadyPage=yes
AllowNoIcons=yes
OutputDir=..\release
OutputBaseFilename={#AppName}-安装程序-{#AppVer}
SetupIconFile=knowask.ico
UninstallDisplayIcon={app}\KnowAsk.exe
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
CloseApplications=yes
RestartApplications=no
AppMutex=Local\KnowAsk.Running
UsePreviousAppDir=yes
ShowLanguageDialog=no
VersionInfoVersion=0.6.22.0
VersionInfoDescription={#AppName} 安装程序
VersionInfoProductName={#AppName}
VersionInfoCompany=KnowAsk

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Messages]
WizardSelectDir=选择安装位置
WizardInstalling=正在安装
WizardPreparing=准备安装
WizardUninstalling=正在卸载
SetupAppTitle=安装 {#AppName}
SetupWindowTitle=安装 {#AppName} KnowAsk — %1
UninstallAppTitle=卸载 {#AppName}
UninstallAppFullTitle=卸载 {#AppName} KnowAsk
ButtonBack=< 上一步(&B)
ButtonNext=下一步(&N) >
ButtonInstall=安装(&I)
ButtonOK=确定
ButtonCancel=取消
ButtonYes=是(&Y)
ButtonNo=否(&N)
ButtonFinish=完成(&F)
ButtonBrowse=浏览(&B)...
ButtonWizardBrowse=浏览(&W)...
BrowseDialogTitle=选择文件夹
BrowseDialogLabel=在下面选择一个文件夹，然后点"确定"。
ClickNext=点"下一步"继续，或点"取消"退出安装。
WelcomeLabel1=欢迎安装 {#AppName} KnowAsk
WelcomeLabel2=接下来会把「{#AppName}」装到你的电脑上。%n%n装好之后，桌面会出现一个「{#AppName}」图标，双击就能用。%n%n建议装在 D 盘（默认就是），不要把程序放到 C 盘——C 盘塞满会让整台电脑变慢。%n%n继续之前，建议先关掉其他正在运行的程序。
SelectDirDesc={#AppName} 装在哪里？
SelectDirLabel3=安装程序会把「{#AppName}」装到下面这个文件夹。
SelectDirBrowseLabel=直接点"下一步"就用这个位置；想换地方（比如换成 D 盘），点"浏览"。
DiskSpaceMBLabel=这个位置至少需要 [mb] MB 空间。
DiskSpaceWarningTitle=磁盘空间不够
DiskSpaceWarning=这个位置只剩 %2 KB 空间，装完需要 %1 KB。%n%n还要继续吗？
SelectTasksDesc=还要做哪些事？
SelectTasksLabel2=勾选你想让安装程序顺手做的事，然后点"下一步"。
ReadyLabel1=可以开始安装了。
ReadyLabel2b=点"安装"开始复制文件，大约需要十几秒。
ReadyMemoDir=安装位置：
ReadyMemoGroup=开始菜单：
ReadyMemoTasks=附加任务：
InstallingLabel=正在安装，请稍等十几秒…
FinishedHeadingLabel={#AppName} 装好了
FinishedLabel=点"完成"就能打开「{#AppName}」。%n%n以后想再打开，双击桌面上的「{#AppName}」图标就行。%n%n你上传的资料会按分类保存在安装目录下的「知识库」文件夹里，随时可以备份或拷走。
ExitSetupTitle=退出安装
ExitSetupMessage=安装还没完成。现在退出的话，程序不会装到电脑上。%n%n确定要退出吗？
ErrorCreatingDir=创建文件夹失败：%1%n%n可能是这个位置没有写入权限，换一个位置（比如 D 盘）再试。
ErrorCloseApplications=有程序正在使用需要更新的文件。请先手动关掉「{#AppName}」，再点"确定"继续。
ErrorExecutingProgram=无法打开程序：%n%1
UninstallAppRunningError=「{#AppName}」现在正在运行。%n%n请先关掉它的窗口，再点"确定"继续卸载，或点"取消"退出。
ConfirmUninstall=确定要卸载「{#AppName}」吗？%n%n只会移除程序本身，你上传的资料会保留。
UninstalledAll=「{#AppName}」已经卸载完成。

[Files]
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "程序数据\*,知识库\*,*.log"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\KnowAsk.exe"; WorkingDir: "{app}"
; 桌面图标无条件创建：不懂电脑的人最认桌面图标，不该让他做选择题
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\KnowAsk.exe"; WorkingDir: "{app}"

[Run]
; 装完就打开：第一次启动要建索引 + 杀软扫新文件，会慢十几秒——
; 放在安装结束这一步，用户心里有预期，也不会以为是"装完打不开"。
Filename: "{app}\KnowAsk.exe"; Description: "现在打开 {#AppName}（第一次约十几秒，会先出启动画面）"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 故意不列「知识库」和「程序数据」：卸载程序不该带走用户自己的资料（反正也不在安装清单里）

[Code]

{ 装/卸之前先把还在跑的「知问」结束掉。
  以前只要有一个关不干净的旧进程挂着互斥量，安装和卸载就会被拦在
  "程序正在运行"这一步，用户除了任务管理器没别的办法。这里直接收掉。 }
procedure KillRunningApp();
var
  Code: Integer;
begin
  Exec('taskkill.exe', '/F /IM KnowAsk.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Sleep(900);
end;

function InitializeSetup(): Boolean;
begin
  KillRunningApp();
  Result := True;
end;

function FirstNonSystemDrive: String;
var
  I: Integer;
begin
  Result := '';
  for I := Ord('D') to Ord('Z') do
    if DirExists(Chr(I) + ':\') then
    begin
      Result := Chr(I);
      Exit;
    end;
end;

procedure InitializeWizard;
var
  Drive: String;
begin
  { 只有"还是默认的 D:\KnowAsk，但这台机器根本没有 D 盘"时才换地方。
    升级安装（值来自上次记录）和命令行 /DIR 指定都不该被覆盖。 }
  if Copy(Uppercase(WizardDirValue), 1, 3) <> 'D:\' then Exit;
  if DirExists(ExtractFileDrive(WizardDirValue) + '\') then Exit;
  Drive := FirstNonSystemDrive;
  if Drive <> '' then
    WizardForm.DirEdit.Text := Drive + ':\KnowAsk'
  else
    WizardForm.DirEdit.Text := ExpandConstant('{localappdata}\Programs\KnowAsk');
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Dir: String;
begin
  Result := True;
  if CurPageID = wpSelectDir then
  begin
    Dir := Uppercase(WizardDirValue);
    if Copy(Dir, 1, 2) = 'C:' then
      if MsgBox('你选的是 C 盘。' + #13#10 + #13#10 +
                'C 盘是系统盘，装在这里会占系统空间；C 盘越满，电脑越容易变慢。' + #13#10 +
                '建议点"否"，回去把位置改成 D 盘（例如 D:\KnowAsk）。' + #13#10 + #13#10 +
                '确定要装在 C 盘吗？', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDNO then
        Result := False;
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
    WizardForm.FinishedLabel.Caption :=
      '「{#AppName}」已经装好了。' + #13#10 + #13#10 +
      '点"完成"就能打开。以后想再用，双击桌面上的「{#AppName}」图标。' + #13#10 + #13#10 +
      '你上传的资料会按分类存在这个文件夹里：' + #13#10 +
      ExpandConstant('{app}') + '\知识库' + #13#10 + #13#10 +
      '想备份或者发给同事，直接拷这个文件夹就行。';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if UninstallSilent then Exit;
  if CurUninstallStep <> usPostUninstall then Exit;
  if not DirExists(ExpandConstant('{app}\知识库')) then Exit;
  MsgBox('程序已经卸载了。' + #13#10 + #13#10 +
         '你上传的资料还在：' + #13#10 +
         ExpandConstant('{app}') + '\知识库' + #13#10 + #13#10 +
         '确认不需要了，可以直接把这个文件夹删掉。', mbInformation, MB_OK);
end;

function InitializeUninstall(): Boolean;
begin
  Result := True;
  KillRunningApp();
  if UninstallSilent then Exit;  { 静默卸载就别弹框，免得脚本/批处理卡住 }
  if MsgBox('卸载只会移除程序本身。' + #13#10 +
            '你上传的资料（安装目录下的「知识库」文件夹）会保留。' + #13#10 + #13#10 +
            '继续卸载吗？', mbConfirmation, MB_YESNO) = IDNO then
    Result := False;
end;


