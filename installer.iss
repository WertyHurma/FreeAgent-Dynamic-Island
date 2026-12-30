; FreeAgent per-user release. Build dist\FreeAgent first; compile with Inno Setup 6.3+.
#define VersionFile FileOpen(AddBackslash(SourcePath) + "hurma_overlay\__init__.py")
#if !VersionFile
  #error Cannot read hurma_overlay\__init__.py
#endif
#define VersionLine Trim(FileRead(VersionFile))
#expr FileClose(VersionFile)
#define VersionPrefix '__version__ = "'
#if Pos(VersionPrefix, VersionLine) != 1
  #error Expected __version__ in quotes on the first line of hurma_overlay\__init__.py
#endif
#define ReleaseVersion Copy(VersionLine, Len(VersionPrefix) + 1, Len(VersionLine) - Len(VersionPrefix) - 1)
#define RunKey "Software\Microsoft\Windows\CurrentVersion\Run"
#define RunValue "FreeagentOverlay"

[Setup]
; Stable across releases: never derive the AppId from ReleaseVersion.
AppId={{1257D3F9-9588-483E-8CC5-0423D3C4B03C}
AppName=FreeAgent
AppVersion={#ReleaseVersion}
VersionInfoVersion={#ReleaseVersion}.0
DefaultDirName={localappdata}\Programs\FreeAgent
UsePreviousAppDir=yes
UsePreviousTasks=yes
DisableDirPage=no
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
DefaultGroupName=FreeAgent
UninstallDisplayIcon={app}\FreeAgent.exe
SetupIconFile=FreeAgent.ico
LicenseFile=LICENSE
OutputDir=Output
OutputBaseFilename=FreeAgent-Setup-v{#ReleaseVersion}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
CloseApplicationsFilter=FreeAgent.exe
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[CustomMessages]
english.StartMenuShortcut=Create a Start menu shortcut
russian.StartMenuShortcut=Создать ярлык в меню «Пуск»
english.AutoStart=Start FreeAgent when I sign in to Windows
russian.AutoStart=Запускать FreeAgent при входе в Windows
english.CloseFromTray=FreeAgent could not be closed safely. Choose Exit in its notification-area menu and retry. No user data has been removed.
russian.CloseFromTray=Не удалось безопасно закрыть FreeAgent. Выберите «Выход» в меню значка в области уведомлений и повторите попытку. Данные не удалены.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "startmenuicon"; Description: "{cm:StartMenuShortcut}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "{cm:AutoStart}"; Flags: unchecked

[Files]
Source: "dist\FreeAgent\FreeAgent.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\FreeAgent\*"; Excludes: "\FreeAgent.exe,\LICENSE,\_internal\LICENSE"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\FreeAgent"; Filename: "{app}\FreeAgent.exe"; WorkingDir: "{app}"; AppUserModelID: "FreeAgent.Desktop"; Tasks: startmenuicon
Name: "{userdesktop}\FreeAgent"; Filename: "{app}\FreeAgent.exe"; WorkingDir: "{app}"; AppUserModelID: "FreeAgent.Desktop"; Tasks: desktopicon

[Registry]
; Give the first real launch the old location, even after a silent installation.
Root: HKCU; Subkey: "Software\FreeAgent\Setup"; ValueType: string; ValueName: "LegacyDataDirV1"; ValueData: "{src}"; Flags: uninsdeletevalue uninsdeletekeyifempty; Check: HasPortableSource
; The app's own toggle uses the same value. Uninstall cleanup below is ownership-checked.
Root: HKCU; Subkey: "{#RunKey}"; ValueType: string; ValueName: "{#RunValue}"; ValueData: """{app}\FreeAgent.exe"""; Tasks: autostart
Root: HKCU; Subkey: "{#RunKey}"; ValueType: none; ValueName: "{#RunValue}"; Flags: dontcreatekey deletevalue; Tasks: not autostart; Check: OwnsRunValue

[Run]
Filename: "{app}\FreeAgent.exe"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,FreeAgent}"; Flags: nowait postinstall skipifsilent

[Code]
var
  UpgradeTasksInitialized: Boolean;

function OwnsRunValue: Boolean;
var
  Value: String;
begin
  Result := RegQueryStringValue(HKCU, '{#RunKey}', '{#RunValue}', Value) and
    (CompareText(RemoveQuotes(Trim(Value)), ExpandConstant('{app}\FreeAgent.exe')) = 0);
end;

// Previous task flags cover shortcuts; the running app can change autostart
// afterwards. Reflect the live value once without overriding a wizard choice.
procedure CurPageChanged(CurPageID: Integer);
var
  PreviousDir, Arg: String;
  I: Integer;
begin
  if (CurPageID <> wpSelectTasks) or UpgradeTasksInitialized or WizardSilent then Exit;
  UpgradeTasksInitialized := True;
  for I := 1 to ParamCount do begin
    Arg := UpperCase(ParamStr(I));
    if (Pos('/TASKS=', Arg) = 1) or (Pos('/MERGETASKS=', Arg) = 1) or
       (Pos('/LOADINF=', Arg) = 1) then Exit;
  end;
  if RegQueryStringValue(HKCU, ExpandConstant(
       'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#SetupSetting("AppId")}_is1'),
       'InstallLocation', PreviousDir) and
     (CompareText(RemoveBackslashUnlessRoot(PreviousDir),
                  RemoveBackslashUnlessRoot(ExpandConstant('{app}'))) = 0) then begin
    if OwnsRunValue then WizardSelectTasks('autostart')
    else WizardSelectTasks('!autostart');
  end;
end;

function HasPortableSource: Boolean;
var
  SourceDir: String;
begin
  SourceDir := ExpandConstant('{src}');
  Result := (Length(SourceDir) >= 3) and (Copy(SourceDir, 2, 2) = ':\') and
    (CompareText(SourceDir, ExpandConstant('{app}')) <> 0) and
    FileExists(AddBackslash(SourceDir) + 'FreeAgent.exe');
end;

// CloseApplications is a Setup feature, not an Uninstall feature. For uninstall,
// use the same OS shutdown mechanism, but register only a matching process, not
// all processes named FreeAgent or every program holding a file in {app}.
type
  TWinFileTime = record
    LowPart, HighPart: Cardinal;
  end;
  TRmProcess = record
    ProcessId: Cardinal;
    Started: TWinFileTime;
  end;

function WinOpenProcess(Access: Cardinal; Inherit: BOOL; PID: Cardinal): THandle;
  external 'OpenProcess@kernel32.dll stdcall';
function WinCloseHandle(Handle: THandle): BOOL;
  external 'CloseHandle@kernel32.dll stdcall';
function WinGetProcessTimes(Handle: THandle; var Started, Ended, Kernel, User: TWinFileTime): BOOL;
  external 'GetProcessTimes@kernel32.dll stdcall';
function WinImageName(Handle: THandle; Flags: Cardinal; Buffer: String; var Count: Cardinal): BOOL;
  external 'QueryFullProcessImageNameW@kernel32.dll stdcall';
function RmStartSession(var Session: Cardinal; Flags: Cardinal; Key: String): Cardinal;
  external 'RmStartSession@rstrtmgr.dll stdcall';
function RmRegisterResources(Session, Files: Cardinal; FileList: Cardinal;
  Apps: Cardinal; var App: TRmProcess; Services: Cardinal; ServiceList: Cardinal): Cardinal;
  external 'RmRegisterResources@rstrtmgr.dll stdcall';
function RmShutdown(Session, Flags: Cardinal; Callback: Cardinal): Cardinal;
  external 'RmShutdown@rstrtmgr.dll stdcall';
function RmEndSession(Session: Cardinal): Cardinal;
  external 'RmEndSession@rstrtmgr.dll stdcall';

function ReleaseInstalledExecutable(const Target: String): Boolean;
var
  Locator, Services, Matches, Item: Variant;
  Escaped, Key, ImagePath: String;
  I: Integer;
  Session, N: Cardinal;
  Handle: THandle;
  App: TRmProcess;
  Ended, Kernel, User: TWinFileTime;
  Registered: Boolean;
begin
  Result := True;
  if not FileExists(Target) then Exit;
  Escaped := Target;
  StringChangeEx(Escaped, '\', '\\', True);
  Locator := CreateOleObject('WbemScripting.SWbemLocator');
  Services := Locator.ConnectServer('.', 'root\CIMV2');
  Matches := Services.ExecQuery('SELECT ProcessId FROM Win32_Process WHERE ' +
    'Name="FreeAgent.exe" AND ExecutablePath="' + Escaped + '"');
  if Matches.Count = 0 then Exit;

  Result := False;
  Registered := False;
  SetLength(Key, 33);
  if RmStartSession(Session, 0, Key) <> 0 then Exit;
  try
    for I := 0 to Matches.Count - 1 do begin
      Item := Matches.ItemIndex(I);
      App.ProcessId := Item.ProcessId;
      Handle := WinOpenProcess($1000, False, App.ProcessId);  { QUERY_LIMITED_INFORMATION }
      if Handle = 0 then begin
        if DLLGetLastError <> 87 then Exit;  { no longer running }
      end else begin
        try
          N := 32768;
          SetLength(ImagePath, N);
          if not WinImageName(Handle, 0, ImagePath, N) then Exit;
          SetLength(ImagePath, N);
          if CompareText(ImagePath, Target) = 0 then begin
            if not WinGetProcessTimes(Handle, App.Started, Ended, Kernel, User) then Exit;
            if RmRegisterResources(Session, 0, 0, 1, App, 0, 0) <> 0 then Exit;
            Registered := True;
          end;
        finally
          WinCloseHandle(Handle);
        end;
      end;
    end;
    if Registered then begin
      if RmShutdown(Session, 0, 0) <> 0 then Exit;  { no RmForceShutdown }
      Matches := Services.ExecQuery('SELECT ProcessId FROM Win32_Process WHERE ' +
        'Name="FreeAgent.exe" AND ExecutablePath="' + Escaped + '"');
      if Matches.Count <> 0 then Exit;
    end;
    Result := True;
  finally
    RmEndSession(Session);
  end;
end;

function InitializeUninstall: Boolean;
begin
  try
    Result := ReleaseInstalledExecutable(ExpandConstant('{app}\FreeAgent.exe'));
  except
    Log(GetExceptionMessage);
    Result := False;
  end;
  if not Result then
    SuppressibleMsgBox(CustomMessage('CloseFromTray'), mbError, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
begin
  if (Step = usPostUninstall) and OwnsRunValue then
    RegDeleteValue(HKCU, '{#RunKey}', '{#RunValue}');
  { Deliberately keep %APPDATA%\FreeAgent. Never recursively delete a user-chosen directory. }
end;
