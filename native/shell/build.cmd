@echo off
rem Builds FlickerShell.dll (Windows 11 context menu) and menutest.exe into build\shell.
rem Needs Visual Studio 2022+ with "Desktop development with C++".
setlocal
set "HERE=%~dp0"
set "OUT=%HERE%..\..\build\shell"
if not exist "%OUT%" mkdir "%OUT%"

set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
for /f "usebackq delims=" %%i in (`call "%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VS=%%i"
if not defined VS (echo Visual Studio C++ tools not found & exit /b 1)
call "%VS%\VC\Auxiliary\Build\vcvars64.bat" >nul 2>nul || exit /b 1

rem /MT: static CRT so the DLL loaded into explorer.exe has no runtime dependency.
set "FLAGS=/nologo /O2 /W4 /EHsc /std:c++17 /MT /DUNICODE /D_UNICODE /DNOMINMAX"
cl %FLAGS% /LD "%HERE%FlickerShell.cpp" /Fo"%OUT%\\" /Fe"%OUT%\FlickerShell.dll" ^
   /link /DEF:"%HERE%FlickerShell.def" shlwapi.lib shell32.lib ole32.lib user32.lib runtimeobject.lib || exit /b 1
cl %FLAGS% "%HERE%menutest.cpp" /Fo"%OUT%\\" /Fe"%OUT%\menutest.exe" ^
   /link shell32.lib ole32.lib user32.lib || exit /b 1
echo Built %OUT%\FlickerShell.dll
