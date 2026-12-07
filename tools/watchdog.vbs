' Launch watchdog.ps1 with no console window.
' Why: schtasks + powershell -WindowStyle Hidden still creates a console window
' for a split second (the window exists before it gets hidden), which shows up as
' a black box flashing on screen every few minutes. wscript + Run(..., 0, False)
' asks the shell for a hidden window from the start, so nothing flashes.
'
' Task action should be:
'   wscript.exe "D:\path\to\tools\watchdog.vbs"

Dim sh, fso, here, cmd
Set sh  = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

here = fso.GetParentFolderName(WScript.ScriptFullName)
cmd  = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File """ & here & "\watchdog.ps1"""

sh.Run cmd, 0, False