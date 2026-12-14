; Inno Setup Script for Universal Media Downloader v3.5.3
#define MyAppName "Universal Media Downloader"
#define MyAppVersion "3.5.3"
#define MyAppPublisher "Magerko & MrPablo"
#define MyAppURL "https://github.com/dimalinau-lab/universal-media-downloader-2"
#define MyAppExeName "Windows3.3.UMD.exe"
#define MyLegacyAliasExeName "Universal_Media_Downloader.exe"
#ifndef ProjectDir
  #define ProjectDir "."
#endif
#ifndef DistDir
  #define DistDir "{#ProjectDir}\output\Windows3.3.UMD"
#endif

[Setup]
; Basic Application Information
AppId={{9B7C726A-01D5-4E83-A816-64F7E666C2F1}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}

; Destination Directories
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
LicenseFile={#ProjectDir}\LICENSE

; Process management during install / update (gracefully close & restart running app)
CloseApplications=yes
RestartApplications=yes
CloseApplicationsFilter=*.exe,Windows*.UMD.exe,Universal_Media_Downloader*.exe

; Output
OutputDir={#ProjectDir}\output
OutputBaseFilename=Universal_Media_Downloader_v3.5.3_Setup
SetupIconFile={#ProjectDir}\assets\icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}

; High-ratio LZMA2 solid compression
Compression=lzma2/ultra64
SolidCompression=yes

; Modern visual style
WizardStyle=modern
DisableProgramGroupPage=yes
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog

; 64-bit Windows compatibility
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "ukrainian"; MessagesFile: "compiler:Languages\Ukrainian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Удаление устаревших версионированных исполняемых файлов из папки приложения
Type: files; Name: "{app}\Windows*.UMD.exe"
Type: files; Name: "{app}\Windows*.exe"
Type: files; Name: "{app}\*.old"
Type: filesandordirs; Name: "{app}\_internal.old"
; Удаление устаревших ярлыков с рабочего стола и меню Пуск перед созданием новых
Type: files; Name: "{autodesktop}\Windows*.lnk"
Type: files; Name: "{autodesktop}\{#MyAppName}*.lnk"
Type: files; Name: "{commondesktop}\Windows*.lnk"
Type: files; Name: "{commondesktop}\{#MyAppName}*.lnk"
Type: files; Name: "{group}\Windows*.lnk"
Type: files; Name: "{group}\{#MyAppName}*.lnk"

[Files]
; Основной постоянный исполняемый файл
Source: "{#DistDir}\Windows3.3.UMD.exe"; DestDir: "{app}"; DestName: "{#MyAppExeName}"; Flags: ignoreversion
; Совместимый псевдоним для ярлыков
Source: "{#DistDir}\Windows3.3.UMD.exe"; DestDir: "{app}"; DestName: "{#MyLegacyAliasExeName}"; Flags: ignoreversion
; Все остальные ресурсы и библиотеки сборки
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "Windows3.3.UMD.exe,data\portable.dat,data\settings.ini,data\history.json,logs\*.log"

[Dirs]
Name: "{app}\logs"; Permissions: users-modify
Name: "{app}\data"; Permissions: users-modify
Name: "{app}\browser_profile"; Permissions: users-modify

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent runascurrentuser
