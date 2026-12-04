Unicode true
Name "Amiri Cut Desktop"
OutFile "${OUT}/AmiriCut-Windows-x64-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\AmiriCutDesktop"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 32
Icon "${ICONFILE}"
UninstallIcon "${ICONFILE}"
!include "MUI2.nsh"
!include "x64.nsh"
!define MUI_PAGE_CUSTOMFUNCTION_PRE CheckPlatform
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_FUNCTION Launch
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
VIProductVersion 1.0.0.0
VIAddVersionKey "ProductName" "Amiri Cut Desktop"
VIAddVersionKey "FileVersion" "1.0.0"
VIAddVersionKey "FileDescription" "Amiri Cut Desktop Setup"
VIAddVersionKey "LegalCopyright" "Amiri Cut Desktop contributors"
Function CheckPlatform
  ${IfNot} ${RunningX64}
    MessageBox MB_OK "Amiri Cut Desktop requires 64-bit Windows."
    Abort
  ${EndIf}
FunctionEnd
Function Launch
  SetOutPath "$INSTDIR\runtime"
  Exec '"$INSTDIR\runtime\pythonw.exe" "$INSTDIR\runtime\editor.py"'
FunctionEnd
Section
  SetOutPath "$INSTDIR\runtime"
  !cd "${PAYLOAD}"
  File /r "*"
  CreateShortcut "$DESKTOP\Amiri Cut.lnk" "$INSTDIR\runtime\pythonw.exe" '"$INSTDIR\runtime\editor.py"' "$INSTDIR\runtime\amiri.ico"
  CreateShortcut "$SMPROGRAMS\Amiri Cut.lnk" "$INSTDIR\runtime\pythonw.exe" '"$INSTDIR\runtime\editor.py"' "$INSTDIR\runtime\amiri.ico"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AmiriCutDesktop" "DisplayName" "Amiri Cut Desktop"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AmiriCutDesktop" "DisplayVersion" "1.0.0"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AmiriCutDesktop" "DisplayIcon" "$INSTDIR\runtime\amiri.ico"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AmiriCutDesktop" "UninstallString" '"$INSTDIR\Uninstall.exe"'
SectionEnd
Section "Uninstall"
  Delete "$DESKTOP\Amiri Cut.lnk"
  Delete "$SMPROGRAMS\Amiri Cut.lnk"
  RMDir /r "$INSTDIR\runtime"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AmiriCutDesktop"
SectionEnd
