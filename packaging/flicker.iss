; Flicker installer (Inno Setup 6). Built by scripts/build.py, which passes:
;   /DAppVersion=0.1.0  /DDistDir=...\build\dist\Flicker  /DBuildDir=...\build
;   /DSignedMenuPackage=1   (only when the Windows 11 menu package was signed)
;
; Installs per user (no admin): %LOCALAPPDATA%\Programs\Flicker.
; Also: right-click menu, "Open with" entries, Windows 11 menu (signed builds), and on
; uninstall removes every one of them (plus, if you choose, your settings).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6B0B7F7E-5C4D-4F7B-9D2A-5A3E1F1C9A10}
AppName=Flicker
AppVersion={#AppVersion}
AppVerName=Flicker {#AppVersion}
AppPublisher=Flicker
AppPublisherURL=https://github.com/ryxn3/flicker
VersionInfoVersion={#AppVersion}
VersionInfoProductName=Flicker
VersionInfoDescription=Flicker installer
DefaultDirName={localappdata}\Programs\Flicker
DefaultGroupName=Flicker
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#BuildDir}
OutputBaseFilename=Flicker-{#AppVersion}-setup
SetupIconFile=..\assets\icons\flicker.ico
UninstallDisplayIcon={app}\Flicker.exe
UninstallDisplayName=Flicker
WizardStyle=modern
WizardImageFile={#BuildDir}\wizard.bmp
WizardSmallImageFile={#BuildDir}\wizard-small.bmp
LicenseFile=..\LICENSE
Compression=lzma2/max
SolidCompression=yes
; Close a running Flicker (player or tools helper) before updating/uninstalling.
AppMutex=Local\FlickerPlayerServer,Local\FlickerToolsServer
CloseApplications=yes
MinVersion=10.0.17763

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "contextmenu"; Description: "Add ""Flicker"" to the right-click menu of media files (convert, compress, trim, edit info...)"
Name: "openwith"; Description: "List Flicker under ""Open with"" for media files (doesn't change your default player)"
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Flicker"; Filename: "{app}\Flicker.exe"
Name: "{autoprograms}\Flicker Tools"; Filename: "{app}\Flicker.exe"; Parameters: "--tools hub"; IconFilename: "{app}\assets\icons\flicker.ico"
Name: "{autoprograms}\Shutter"; Filename: "{app}\Shutter.exe"; IconFilename: "{app}\assets\shutter\shutter.ico"; Comment: "View and edit photos"
Name: "{autoprograms}\Reel"; Filename: "{app}\Reel.exe"; IconFilename: "{app}\assets\reel\reel.ico"; Comment: "Edit videos on a timeline"
Name: "{autodesktop}\Flicker"; Filename: "{app}\Flicker.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Flicker.exe"; Parameters: "--install-menu"; Tasks: contextmenu; Flags: runhidden; StatusMsg: "Adding the right-click menu..."
Filename: "{app}\Flicker.exe"; Parameters: "--register-app"; Tasks: openwith; Flags: runhidden; StatusMsg: "Adding Open with entries..."
#ifdef SignedMenuPackage
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Get-AppxPackage -Name Flicker.ShellExtension | Remove-AppxPackage; Add-AppxPackage -Path '{app}\Flicker-ContextMenu.msix' -ExternalLocation '{app}'"""; Tasks: contextmenu; Flags: runhidden; StatusMsg: "Adding the Windows 11 menu..."
#endif
Filename: "{app}\Flicker.exe"; Description: "Start Flicker"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\Flicker.exe"; Parameters: "--uninstall-menu"; Flags: runhidden; RunOnceId: "menu"
Filename: "{app}\Flicker.exe"; Parameters: "--unregister-app"; Flags: runhidden; RunOnceId: "openwith"
Filename: "powershell.exe"; Parameters: "-NoProfile -Command ""Get-AppxPackage -Name Flicker.ShellExtension | Remove-AppxPackage"""; Flags: runhidden; RunOnceId: "msix"

[UninstallDelete]
; Files Flicker creates next to itself at runtime (none by design, but be thorough).
Type: filesandordirs; Name: "{app}\__pycache__"

[Code]
// Your settings are only removed when you explicitly say so in an interactive uninstall.
// A silent uninstall (/SILENT, /VERYSILENT, updates, scripts) never deletes them: a plain
// MsgBox is answered automatically in silent mode, so we don't ask at all then, and the
// question uses SuppressibleMsgBox with "No" as the answer if it is ever suppressed.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Folder: String;
begin
  if CurUninstallStep <> usPostUninstall then
    exit;
  if UninstallSilent then
    exit;
  Folder := ExpandConstant('{userappdata}\Flicker');
  if not DirExists(Folder) then
    exit;
  // (No line may start with '#': Inno's preprocessor would read it as a directive.)
  if SuppressibleMsgBox('Also remove your Flicker settings, history, themes and plugins?' + #13#10 +
                        '(' + Folder + ')', mbConfirmation,
                        MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
    DelTree(Folder, True, True, True);
end;
