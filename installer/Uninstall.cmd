@echo off
chcp 65001 >nul
if not exist "%~dp0files\uninstall.ps1" goto unzip
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0files\uninstall.ps1"
if errorlevel 1 pause
exit /b
:unzip
echo.
echo  Please extract the ZIP first, then run Uninstall.cmd again.
echo  압축을 먼저 풀어 주세요. (ZIP 파일 우클릭 - 압축 풀기)
echo.
pause
