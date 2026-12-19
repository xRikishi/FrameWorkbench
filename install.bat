@echo off
setlocal
cd /d "%~dp0"

echo ========================================
echo        FrameWorkbench - installation
echo ========================================
echo.

where powershell.exe >nul 2>nul
if errorlevel 1 (
    echo ERROR: Windows PowerShell was not found.
    echo This installer requires Windows PowerShell 5.1 or newer.
    echo.
    pause
    exit /b 1
)

powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
set "INSTALL_EXIT_CODE=%ERRORLEVEL%"

echo.
if not "%INSTALL_EXIT_CODE%"=="0" (
    echo Installation failed. Review the error messages above.
) else (
    echo Installation completed successfully.
    echo You can now launch FrameWorkbench using start.bat.
)
echo.
pause
exit /b %INSTALL_EXIT_CODE%
