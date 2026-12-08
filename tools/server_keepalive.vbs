' Launch server_keepalive.ps1 with no console window.
' Task action:
'   wscript.exe "D:\Repos\orca-agent-bridge\tools\server_keepalive.vbs"

Dim sh, fso, here, cmd
Set sh  = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

here = fso.GetParentFolderName(WScript.ScriptFullName)
cmd  = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File """ & here & "\server_keepalive.ps1"""

sh.Run cmd, 0, False