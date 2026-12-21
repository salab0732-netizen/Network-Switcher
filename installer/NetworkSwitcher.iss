; مثبّت Network Switcher (Inno Setup 6) — يثبّت في Program Files (مجلد لا يكتب فيه إلا المدير)،
; فالمهمة المجدولة بصلاحيات عليا لا يمكن استغلالها باستبدال الملف (B12).
; البناء: iscc /DMyAppVersion=10.0 installer\NetworkSwitcher.iss   (بعد PyInstaller --onedir)
#ifndef MyAppVersion
  #define MyAppVersion "0.0"
#endif

[Setup]
AppId={{8F2D6C1A-5B7E-4C1D-9A3E-2F6B8D4C7E11}
AppName=Network Switcher
AppVersion={#MyAppVersion}
AppVerName=Network Switcher {#MyAppVersion}
AppPublisher=DTW ELBAYADH
DefaultDirName={autopf}\NetworkSwitcher
DefaultGroupName=Network Switcher
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=NetworkSwitcher-Setup-{#MyAppVersion}
SetupIconFile=..\app.ico
UninstallDisplayIcon={app}\NetworkSwitcher.exe
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force
MinVersion=10.0
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\NetworkSwitcher\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\app.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Network Switcher"; Filename: "{app}\NetworkSwitcher.exe"; IconFilename: "{app}\app.ico"
Name: "{autodesktop}\Network Switcher"; Filename: "{app}\NetworkSwitcher.exe"; IconFilename: "{app}\app.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\NetworkSwitcher.exe"; Description: "{cm:LaunchProgram,Network Switcher}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; استعادة إعدادات ويندوز وحذف قواعد العزل قبل الإزالة، ثم حذف مهمة التشغيل التلقائي
Filename: "{app}\NetworkSwitcher.exe"; Parameters: "--reset --no-probe"; Flags: runhidden waituntilterminated; RunOnceId: "NSReset"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN ""DTW Network Switcher"" /F"; Flags: runhidden; RunOnceId: "NSTask"
