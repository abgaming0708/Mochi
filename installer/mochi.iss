; mochi.iss - makes Mochi-Setup.exe with Inno Setup 6.7 or newer.
;
;   ISCC.exe /DAppVersion=1.0.0 installer\mochi.iss       (after building dist\Mochi with PyInstaller)
;
; GitHub does this by itself for every version tag: see .github\workflows\installer.yml.
; Mochi is installed for one user, without admin rights. The speech model for "Talk to Mochi" is
; big, so it isn't inside: Setup downloads it if you leave that box ticked, and checks its SHA-256.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define Home "https://github.com/abgaming0708/Mochi"
#define Id "41B0FD5A-B284-4B7D-ACC9-E9A097EEF6C3"
; the same fixed version and checksums as scripts\get_speech_model.py
#define Speech "https://huggingface.co/Systran/faster-whisper-small.en/resolve/d1d751a5f8271d482d14ca55d9e2deeebbae577f/"

[Setup]
AppId={{{#Id}}
AppName=Mochi
AppVersion={#AppVersion}
AppVerName=Mochi {#AppVersion}
AppPublisher=Abdullah
AppPublisherURL={#Home}
AppSupportURL={#Home}/issues
VersionInfoVersion={#AppVersion}
VersionInfoDescription=Mochi Setup
DefaultDirName={autopf}\Mochi
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Windows 11
MinVersion=10.0.22000
; one page with two boxes, then it installs
DisableWelcomePage=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
CloseApplications=force
RestartApplications=no
SetupIconFile=..\assets\mochi.ico
UninstallDisplayIcon={app}\Mochi.exe
UninstallDisplayName=Mochi
WizardStyle=modern dark polar hidebevels includetitlebar
WizardBackImageFile=world.png
WizardImageFile=
WizardSmallImageFile=
OutputDir=..\dist
OutputBaseFilename=Mochi-Setup
Compression=lzma2/max
SolidCompression=yes

[Messages]
SetupWindowTitle=Mochi
WizardSelectTasks=Hi, I'm Mochi!
SelectTasksDesc=Your cute desktop companion
SelectTasksLabel2=Tick what you'd like and press Install. That's all.
WizardPreparing=One moment
PreparingDesc=Getting everything ready for Mochi
WizardInstalling=Mochi is moving in
InstallingLabel=This takes about a minute.
FinishedHeadingLabel=Mochi is home!
FinishedLabelNoIcons=Look for the little island at the top of your screen.
FinishedLabel=Look for the little island at the top of your screen.
ClickFinish=You'll also find Mochi in your Start menu.

[Tasks]
Name: "desktopicon"; Description: "Put Mochi on my desktop"
Name: "voice"; Description: "Talk to Mochi with my voice (downloads 486 MB more)"

[InstallDelete]
; an update starts with clean program files; the speech model beside them stays
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Mochi\*"; DestDir: "{app}"; Excludes: "\_internal\speech-model"; Flags: recursesubdirs ignoreversion
; model.bin comes last: Mochi only looks for that one
Source: "{tmp}\config.json"; DestDir: "{app}\speech-model"; Flags: external skipifsourcedoesntexist ignoreversion
Source: "{tmp}\tokenizer.json"; DestDir: "{app}\speech-model"; Flags: external skipifsourcedoesntexist ignoreversion
Source: "{tmp}\vocabulary.txt"; DestDir: "{app}\speech-model"; Flags: external skipifsourcedoesntexist ignoreversion
Source: "{tmp}\model.bin"; DestDir: "{app}\speech-model"; Flags: external skipifsourcedoesntexist ignoreversion

[Icons]
Name: "{autoprograms}\Mochi"; Filename: "{app}\Mochi.exe"; WorkingDir: "{app}"; Comment: "Your cute desktop companion"
Name: "{autodesktop}\Mochi"; Filename: "{app}\Mochi.exe"; WorkingDir: "{app}"; Comment: "Your cute desktop companion"; Tasks: desktopicon

[Run]
Filename: "{app}\Mochi.exe"; WorkingDir: "{app}"; Description: "Say hi to Mochi now"; Flags: nowait postinstall skipifsilent

[Code]
const
  WebView2 = 'EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  SpeechSize = 483545366;

var
  Download: TDownloadWizardPage;

{ Mochi's windows are drawn by WebView2. Windows 11 always brings it, but some people remove it. }
function HasWebView2: Boolean;
var
  Version: String;
begin
  Result := (RegQueryStringValue(HKLM32, 'SOFTWARE\Microsoft\' + WebView2, 'pv', Version)
          or RegQueryStringValue(HKCU, 'Software\Microsoft\' + WebView2, 'pv', Version))
          and (Version <> '') and (Version <> '0.0.0.0');
end;

function InitializeSetup: Boolean;
var
  Code: Integer;
begin
  Result := HasWebView2;
  if not Result then
    if SuppressibleMsgBox('Mochi needs Microsoft Edge WebView2, and this PC doesn''t have it.' + #13#10 + #13#10 +
        'Open Microsoft''s download page? Install it there, then start Mochi Setup again.', mbConfirmation, MB_YESNO, IDNO) = IDYES then
      ShellExec('open', 'https://developer.microsoft.com/microsoft-edge/webview2/', '', '', SW_SHOWNORMAL, ewNoWait, Code);
end;

procedure InitializeWizard;
begin
  Download := CreateDownloadPage('Teaching Mochi to listen', 'This is the big part (486 MB). No time? Press Stop: Mochi works without it.', nil);
  Download.ShowBaseNameInsteadOfUrl := True;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpSelectTasks then
    WizardForm.NextButton.Caption := SetupMessage(msgButtonInstall)     { there's no page between this one and installing }
  else if CurPageID = wpInstalling then
    WizardForm.FilenameLabel.Visible := False;                          { long paths, of no use to anybody }
end;

function HasSpeech: Boolean;
var
  Size: Int64;
begin
  Result := FileSize64(ExpandConstant('{app}\speech-model\model.bin'), Size) and (Size = SpeechSize);
end;

{ Fetch the speech model. When that doesn't work, Mochi can still be installed without it. }
function NextButtonClick(CurPageID: Integer): Boolean;
var
  Why: String;
begin
  Result := True;
  if (CurPageID <> wpSelectTasks) or not WizardIsTaskSelected('voice') or HasSpeech then
    Exit;
  Download.Clear;
  Download.Add('{#Speech}config.json', 'config.json', '666a9605530ac1f61fa8177f3702b4dacec9966749e42610839fcc32661d5fae');
  Download.Add('{#Speech}tokenizer.json', 'tokenizer.json', '929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df');
  Download.Add('{#Speech}vocabulary.txt', 'vocabulary.txt', 'ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf');
  Download.Add('{#Speech}model.bin', 'model.bin', '62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a');
  Download.Show;
  try
    try
      Download.Download;
    except
      if Download.AbortedByUser then
        Why := 'The download was stopped.'
      else begin
        Why := 'The voice part couldn''t be downloaded.';
        Log(GetExceptionMessage);
      end;
      DeleteFile(ExpandConstant('{tmp}\model.bin'));
      Result := SuppressibleMsgBox(Why + #13#10 + #13#10 + 'Install Mochi without it? Everything else works, and you can run ' +
        'this setup again later to add it.', mbConfirmation, MB_YESNO, IDYES) = IDYES;
    end;
  finally
    Download.Hide;
  end;
end;

function AskMochi(const Flag: String): Boolean;
var
  Code: Integer;
begin
  Result := Exec(ExpandConstant('{app}\Mochi.exe'), Flag, '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
end;

{ An update: let the running Mochi save its things and close. (A copy that this setup didn't
  install may not know --quit; Windows closes that one.) }
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  if RegKeyExists(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{{#Id}}_is1')
      and FileExists(ExpandConstant('{app}\Mochi.exe')) then
    AskMochi('--quit');
  Result := '';
end;

{ Focus mode blocks sites in Windows' hosts file. Are Mochi's lines still in there? }
function SitesBlocked: Boolean;
var
  Hosts: AnsiString;
begin
  Result := LoadStringFromFile(ExpandConstant('{sys}\drivers\etc\hosts'), Hosts) and (Pos('MOCHI FOCUS BLOCK', String(Hosts)) > 0);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep <> usUninstall then
    Exit;
  AskMochi('--uninstall');
  if SitesBlocked then begin
    { nobody could unblock them once Mochi is gone, so it stays }
    SuppressibleMsgBox('Focus mode is still blocking some sites, so Mochi wasn''t removed.' + #13#10 + #13#10 +
      'Uninstall again and press Yes when Windows asks: Mochi then unblocks them first.', mbError, MB_OK, IDOK);
    Abort;
  end;
  if SuppressibleMsgBox('Should Mochi also forget everything (settings, notes, to-dos, history and saved keys)?' + #13#10 + #13#10 +
      'Choose No if you might come back.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
    AskMochi('--forget-me');
end;
