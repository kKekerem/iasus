@echo off
setlocal
cd /d "%~dp0"
set "PYTHON=python.exe"
if exist "%LOCALAPPDATA%\Programs\Python\Python310\python.exe" set "PYTHON=%LOCALAPPDATA%\Programs\Python\Python310\python.exe"

echo Tahoe 26.7.3 - Apple tam kurulum paketi
echo Internet baglantisini ve ASUS'u acik birakin. Bolumler kaldigi yerden devam eder.
echo.

powershell.exe -NoLogo -NoProfile -Command "if (Get-CimInstance Win32_Process -Filter 'Name = ''python.exe''' | Where-Object CommandLine -Like '*stage_asus_tahoe_offline.py*') { exit 1 }"
if errorlevel 1 (
    echo Bir Tahoe indirmesi zaten calisiyor. Yalnizca tek pencere acik kalsin.
    pause
    exit /b 1
)

if not exist "InstallAssistant.pkg.integrityDataV1" (
    curl.exe -fLsS --retry 4 --connect-timeout 15 -o "InstallAssistant.integrity.partial" "https://swcdn.apple.com/content/downloads/02/21/142-54128-A_OWMUBNYT6S/xlorkwl2msc8dgn34ayr8dk2jm8xka68z3/InstallAssistant.pkg.integrityDataV1"
    if errorlevel 1 goto failed
    move /y "InstallAssistant.integrity.partial" "InstallAssistant.pkg.integrityDataV1" >nul
    if errorlevel 1 goto failed
)

"%PYTHON%" -u "%~dp0stage_asus_tahoe_offline.py"
if errorlevel 1 goto failed
"%PYTHON%" -u "%~dp0finalize_asus_tahoe_offline.py"
if errorlevel 1 goto failed

echo.
echo HAZIR. Recovery Terminal'de calistirin:
echo bash /Volumes/TAHOE-REC/Tahoe-26.7.3-Offline/Install-Tahoe-Offline.sh
echo.
pause
exit /b 0

:failed
echo.
echo Islem durdu. Yukaridaki hata mesajini kontrol edin ve ayni betigi yeniden acin.
pause
exit /b 1
