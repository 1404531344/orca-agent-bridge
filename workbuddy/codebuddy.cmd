@echo off
rem Orca ACP entry. The real WorkBuddy CLI cannot run bare --acp (it exits at once),
rem so --acp is served by D:\Tools\wb-agent\wb_acp.py, which bridges the CLI's own
rem --serve HTTP ACP gateway to stdio ACP. Everything else goes to the real CLI.
if "%~1"=="--acp" goto bridge
if "%~1"=="--acp-transport" goto bridge
if "%~2"=="--acp" goto bridge
"C:\Users\fz\.workbuddy\binaries\node\versions\22.23.4-6\node.exe" "D:\App\WorkBuddy\versions\5.12.3\resources\app.asar.unpacked\cli\dist\codebuddy-lite-wb.mjs" %*
exit /b %errorlevel%
:bridge
"C:\Users\fz\AppData\Local\Programs\Python\Python312\python.exe" "D:\Tools\wb-agent\wb_acp.py" %*
exit /b %errorlevel%
