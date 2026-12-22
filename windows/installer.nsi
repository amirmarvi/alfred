; Alfred for Windows: the installer, built on Linux by packaging/release-windows.sh (makensis).
; Installs for the signed-in person only (no administrator needed) into %LOCALAPPDATA%\Programs\Alfred,
; with Start menu and Startup shortcuts. Run with /S it is silent: that is how Alfred updates itself
; (core/alfredo/release.py runs the signed, checked installer and this replaces the files and starts Alfred again).
Unicode true
!include "MUI2.nsh"
!include "FileFunc.nsh"

!ifndef VERSION
  !define VERSION "0.0"
!endif
!ifndef STAGE
  !define STAGE "stage"
!endif
!ifndef OUTFILE
  !define OUTFILE "alfred_${VERSION}_setup.exe"
!endif

Name "Alfred"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\Alfred"
RequestExecutionLevel user
SetCompressor /SOLID lzma
BrandingText "Alfred ${VERSION}"
VIProductVersion "1.0.0.0"
VIAddVersionKey "ProductName" "Alfred"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileDescription" "Alfred installer"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Alfred"

!define MUI_ICON "${STAGE}\alfred.ico"
!define MUI_UNICON "${STAGE}\alfred.ico"
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Open Alfred"
!define MUI_FINISHPAGE_RUN_FUNCTION OpenAlfred
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

!define UNINST "Software\Microsoft\Windows\CurrentVersion\Uninstall\Alfred"

; Stop the Alfred that runs from here, so its files can be replaced.
!macro StopAlfred
  IfFileExists "$LOCALAPPDATA\Alfred\alfred.pid" 0 +4
    FileOpen $0 "$LOCALAPPDATA\Alfred\alfred.pid" r
    FileRead $0 $1
    FileClose $0
  StrCmp $1 "" +2
    nsExec::Exec 'taskkill /F /T /PID $1'
  Sleep 1500
!macroend

Function OpenAlfred
  Exec '"$INSTDIR\python\pythonw.exe" "$INSTDIR\alfred.pyw"'
FunctionEnd

Section "Alfred"
  !insertmacro StopAlfred
  ; A clean copy each time: no files left over from older versions.
  RMDir /r "$INSTDIR\lib"
  RMDir /r "$INSTDIR\ui"
  RMDir /r "$INSTDIR\python"
  SetOutPath "$INSTDIR"
  File /r "${STAGE}\*.*"
  WriteUninstaller "$INSTDIR\uninstall.exe"

  CreateShortCut "$SMPROGRAMS\Alfred.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\alfred.pyw"' "$INSTDIR\alfred.ico"
  CreateShortCut "$DESKTOP\Alfred.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\alfred.pyw"' "$INSTDIR\alfred.ico"
  CreateShortCut "$SMSTARTUP\Alfred.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\alfred.pyw" --background' "$INSTDIR\alfred.ico"

  WriteRegStr HKCU "${UNINST}" "DisplayName" "Alfred"
  WriteRegStr HKCU "${UNINST}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINST}" "Publisher" "Alfred"
  WriteRegStr HKCU "${UNINST}" "DisplayIcon" "$INSTDIR\alfred.ico"
  WriteRegStr HKCU "${UNINST}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU "${UNINST}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINST}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  WriteRegDWORD HKCU "${UNINST}" "EstimatedSize" $0

  ; An update (silent) brings Alfred back in the background; the open window reconnects by itself.
  IfSilent 0 +2
    Exec '"$INSTDIR\python\pythonw.exe" "$INSTDIR\alfred.pyw" --background'
SectionEnd

Section "Uninstall"
  !insertmacro StopAlfred
  Delete "$SMPROGRAMS\Alfred.lnk"
  Delete "$DESKTOP\Alfred.lnk"
  Delete "$SMSTARTUP\Alfred.lnk"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKCU "${UNINST}"
  ; Settings, accounts and conversations stay in %USERPROFILE%\.config\alfredo, in case Alfred comes back.
SectionEnd
