@echo off
chcp 65001 >nul
echo 关闭 Orca -> 写入模型初值 -> 重开 Orca
"C:\Users\fz\AppData\Local\Programs\Python\Python312\python.exe" "D:\Repos\orca-agent-bridge\tools\apply_bot_defaults.py" --yes
echo.
pause