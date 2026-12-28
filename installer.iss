#define AppName "Expense Tracker"
#define AppVersion "1.2.1"
#define AppPublisher "Expense Tracker"

; WebView2 (backlog #4 / plan 10.5): the packaged app renders through pywebview,
; which requires the Microsoft Edge WebView2 Runtime. Windows 10+ normally ships
; the Evergreen runtime already. When it is missing, setup downloads the official
; Evergreen Bootstrapper and installs it silently before copying files.
; Offline installs can bundle the bootstrapper instead: download
; MicrosoftEdgeWebview2Setup.exe (Evergreen Bootstrapper) and place it next to
; this script, then uncomment the following #define.
; #define WebView2BootstrapperFile "MicrosoftEdgeWebview2Setup.exe"
#define WebView2BootstrapperUrl "https://go.microsoft.com/fwlink/?linkid=2099617"

[Setup]
AppId={{E0A6F4D9-1A79-47AF-9D2F-CFAAF5155663}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\ExpenseTracker
DefaultGroupName={#AppName}
OutputDir=dist\installer
OutputBaseFilename=ExpenseTracker-Setup
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\ExpenseTracker.exe
AppMutex=Local\ExpenseTrackerLauncher
CloseApplications=force
CloseApplicationsFilter=ExpenseTracker.exe

[Files]
Source: "dist\ExpenseTracker\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
#ifdef WebView2BootstrapperFile
Source: "{#WebView2BootstrapperFile}"; DestDir: "{tmp}"; Flags: deleteafterinstall
#endif

[Icons]
Name: "{group}\Expense Tracker"; Filename: "{app}\ExpenseTracker.exe"
Name: "{autodesktop}\Expense Tracker"; Filename: "{app}\ExpenseTracker.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; Flags: unchecked

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
; User data lives in %LOCALAPPDATA%\ExpenseTracker and is intentionally retained.

[Code]
const
  // Evergreen Runtime registration. Microsoft documents the machine-wide key as
  // SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5};
  // HKLM32 resolves there when setup runs in 64-bit mode. Per-user installs land
  // under HKCU instead. A 'pv' value of 0.0.0.0 means the key exists but the
  // runtime does not.
  WebView2Key = 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function WebView2RuntimeInstalled(): Boolean;
var
  Pv: String;
begin
  Pv := '';
  Result :=
    RegQueryStringValue(HKLM64, WebView2Key, 'pv', Pv) or
    RegQueryStringValue(HKLM32, WebView2Key, 'pv', Pv) or
    RegQueryStringValue(HKCU64, WebView2Key, 'pv', Pv) or
    RegQueryStringValue(HKCU32, WebView2Key, 'pv', Pv);
  Result := Result and (Pv <> '') and (CompareStr(Pv, '0.0.0.0') <> 0);
end;

function OnWebView2DownloadProgress(const Url: String; const FileName: String; const Progress, ProgressMax: Int64): Boolean;
begin
  Result := True; // keep downloading
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Bootstrapper: String;
  ResultCode: Integer;
begin
  Result := '';

  // Evergreen runtime already present: nothing to install.
  if WebView2RuntimeInstalled() then
    Exit;

#ifdef WebView2BootstrapperFile
  // Bundled bootstrapper: copied to {tmp} by the [Files] entry above.
  Bootstrapper := ExpandConstant('{tmp}\{#WebView2BootstrapperFile}');
#else
  Bootstrapper := ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe');
  try
    DownloadTemporaryFile('{#WebView2BootstrapperUrl}', Bootstrapper, '', @OnWebView2DownloadProgress);
  except
    // Offline machine without the runtime: fail clearly instead of installing
    // an app that cannot start.
    Result := 'Microsoft Edge WebView2 Runtime is required but not installed, and downloading it failed.' + #13#10 +
      'Connect to the internet and rerun setup, or bundle MicrosoftEdgeWebview2Setup.exe next to the installer.';
    Exit;
  end;
#endif

  if WizardForm <> nil then
    WizardForm.StatusLabel.Caption := 'Installing Microsoft Edge WebView2 Runtime...';

  if not Exec(ExpandConstant('"' + Bootstrapper + '"'), '/silent /install', '', SW_SHOW, ewWaitUntilTerminated, ResultCode) then
  begin
    Result := 'The Microsoft Edge WebView2 Runtime installer could not be started. Expense Tracker needs it to run.';
    Exit;
  end;

  if ResultCode <> 0 then
  begin
    Result := 'The Microsoft Edge WebView2 Runtime installer failed (exit code ' + IntToStr(ResultCode) + '). Expense Tracker needs it to run.';
    Exit;
  end;

  if not WebView2RuntimeInstalled() then
    Result := 'Microsoft Edge WebView2 Runtime is still not detected after installation. Expense Tracker needs it to run.';
end;

