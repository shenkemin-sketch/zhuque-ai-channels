@echo off
setlocal
cd /d "%~dp0"
set "arch=%PROCESSOR_ARCHITECTURE%"
if defined PROCESSOR_ARCHITEW6432 set "arch=%PROCESSOR_ARCHITEW6432%"
set "exe="
if /i "%arch%"=="AMD64" set "exe=bin\zhuque-windows-amd64.exe"
if /i "%arch%"=="ARM64" set "exe=bin\zhuque-windows-arm64.exe"
if not defined exe goto missing
if not exist "%exe%" goto missing
echo Zhuque AI - http://127.0.0.1:2022/download
echo May install a trusted root certificate and change the system proxy.
echo Save your proxy settings and exit any other downloader first.
choice /C YN /N /M "Start Zhuque downloader? [Y/N] "
if not "%errorlevel%"=="1" exit /b
"%exe%"
pause
exit /b
:missing
echo Verify the official zhuque-ai-channels.zip package and CPU architecture.
pause
exit /b 1
