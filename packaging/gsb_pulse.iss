; Built by packaging\build.ps1, which passes /DMyAppVersion from pulse\version.py.
#ifndef MyAppVersion
  #error Use packaging\build.ps1
#endif
; DataDir and RunKey can be overridden only to try the uninstaller without touching the real ones.
#ifndef DataDir
  #define DataDir "{userappdata}\GSBPulseHardened"
#endif
#ifndef RunKey
  #define RunKey "Software\Microsoft\Windows\CurrentVersion\Run"
#endif
#define MyAppName "GSB Pulse Hardened"
#define MyAppPublisher "sublimisking"
#define MyAppURL "https://github.com/sublimisking/gsb-pulse-hardened"
#define MyAppExeName "GSB Pulse Hardened.exe"

[Setup]
AppId={{7996EA5B-97E1-4A0D-9854-B241680AABB6}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
VersionInfoVersion={#MyAppVersion}
; The app's mutex (host\instance.py).
AppMutex=Global\GSBPulseHardened_SingleInstance_Mutex_v1
DefaultDirName={localappdata}\Programs\GSB Pulse Hardened
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=GSB-Pulse-Hardened-Setup
SetupIconFile=..\assets\gsb_pulse.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
turkish.DesktopTask=Masaüstü kısayolu oluştur
english.DesktopTask=Create a desktop shortcut
turkish.StartupTask=Windows açılışında arka planda başlat
english.StartupTask=Start in the background with Windows
turkish.TaskGroup=Ek görevler:
english.TaskGroup=Additional tasks:
turkish.RunApp=GSB Pulse Hardened uygulamasını başlat
english.RunApp=Launch GSB Pulse Hardened
turkish.RestoreDns=GSB Pulse Hardened bu bilgisayarın DNS ayarını değiştirmiş. Önceki ayar geri yüklensin mi? (Windows yönetici izni isteyebilir.)
english.RestoreDns=GSB Pulse Hardened changed this computer's DNS setting. Restore the previous one? (Windows may ask for administrator permission.)
turkish.RestoreDnsFailed=DNS ayarı geri yüklenemedi. Windows ağ ayarlarından DNS'i "Otomatik" yapabilirsiniz.
english.RestoreDnsFailed=The DNS setting could not be restored. You can set DNS back to "Automatic" in Windows network settings.
turkish.DeleteData=Kayıtlı hesaplar, ayarlar ve kayıt dosyaları da silinsin mi?
english.DeleteData=Also delete saved accounts, settings and logs?
turkish.BothApps=GSB Pulse bu bilgisayarda kuruluysa olduğu gibi kalır. İki uygulamayı aynı anda çalıştırmayın.
english.BothApps=GSB Pulse, if installed on this computer, stays as it is. Do not run both apps at the same time.

[Tasks]
Name: "desktopicon"; Description: "{cm:DesktopTask}"; GroupDescription: "{cm:TaskGroup}"
Name: "startup"; Description: "{cm:StartupTask}"; GroupDescription: "{cm:TaskGroup}"; Flags: unchecked

[InstallDelete]
; Files that a new version no longer has.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\build\app\GSB Pulse Hardened\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{#MyAppName} Kaldır"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
; Same command as pulse\system\autostart.py writes. The second line removes it on uninstall whoever set it.
Root: HKCU; Subkey: "{#RunKey}"; ValueType: string; ValueName: "GSBPulseHardened"; ValueData: """{app}\{#MyAppExeName}"" --minimized"; Tasks: startup; Check: not IsUpdate
Root: HKCU; Subkey: "{#RunKey}"; ValueType: none; ValueName: "GSBPulseHardened"; Flags: dontcreatekey uninsdeletevalue

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:RunApp}"; Flags: nowait postinstall skipifsilent
; The in-app update runs this installer silently and wants the app back afterwards.
Filename: "{app}\{#MyAppExeName}"; Flags: nowait skipifnotsilent; Check: IsUpdate

[Code]
function IsUpdate: Boolean;
begin
  Result := Pos('/UPDATE', Uppercase(GetCmdTail)) > 0;
end;

{ The app that started the update is still closing; give it up to 30 s before the AppMutex check. }
function InitializeSetup: Boolean;
var
  I: Integer;
begin
  I := 0;
  while IsUpdate and CheckForMutexes('Global\GSBPulseHardened_SingleInstance_Mutex_v1') and (I < 300) do
  begin
    Sleep(100);
    I := I + 1;
  end;
  Result := True;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := MemoDirInfo + NewLine + NewLine;
  if MemoTasksInfo <> '' then
    Result := Result + MemoTasksInfo + NewLine + NewLine;
  Result := Result + CustomMessage('BothApps');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: String;
  Code: Integer;
begin
  { A silent uninstall asks nothing: DNS is left alone (it needs a UAC prompt) and user data stays. }
  if (CurUninstallStep <> usUninstall) or UninstallSilent then
    exit;
  Data := ExpandConstant('{#DataDir}');
  { The app deletes dns.json as soon as the previous DNS is back in effect. }
  if FileExists(Data + '\dns.json') then
    if MsgBox(CustomMessage('RestoreDns'), mbConfirmation, MB_YESNO) = IDYES then
      if not Exec(ExpandConstant('{app}\{#MyAppExeName}'), '--restore-dns', '', SW_SHOWNORMAL, ewWaitUntilTerminated, Code) or (Code <> 0) then
        MsgBox(CustomMessage('RestoreDnsFailed'), mbError, MB_OK);
  if DirExists(Data) then
    if MsgBox(CustomMessage('DeleteData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(Data, True, True, True);
end;
