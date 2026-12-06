# 为桌面工具「orca智能体增加」在桌面上建一个快捷方式。
# 用法：右键「使用 PowerShell 运行」，或在 PowerShell 里执行：
#   powershell -ExecutionPolicy Bypass -File .\make_desktop_shortcut.ps1
# 找不到合适的 Python 时可以指定：
#   powershell -ExecutionPolicy Bypass -File .\make_desktop_shortcut.ps1 -Python "C:\Path\to\python.exe"
# 已经有同名快捷方式时会覆盖成现在的路径。
param([string]$Python = '')

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $here 'agent_adder.py'
if (-not (Test-Path $script)) { throw "找不到 $script" }

# 工具窗口用的是 Python 自带的 tkinter，所以要挑一个带 tkinter 的 Python。
# 有些程序会把自己的 Python 放到 PATH 最前面（例如某些助手类软件自带的运行时），要跳过。
function Test-UsablePython($exe) {
    if (-not $exe -or -not (Test-Path $exe)) { return $false }
    if ($exe -match 'sandbox_runtime|WindowsApps') { return $false }
    return Test-Path (Join-Path (Split-Path $exe) 'Lib\tkinter')
}

if (-not $Python) {
    $Python = (Get-Command python -All -ErrorAction SilentlyContinue |
               ForEach-Object { $_.Source } | Where-Object { Test-UsablePython $_ } | Select-Object -First 1)
}
if (-not (Test-UsablePython $Python)) {
    throw '没有找到带 tkinter 的 Python 3。请先安装 Python 3（安装时勾选 tcl/tk 和 Add to PATH），或用 -Python 参数指定 python.exe 的位置。'
}
$pythonw = Join-Path (Split-Path $Python) 'pythonw.exe'
if (-not (Test-Path $pythonw)) { $pythonw = $Python }

$desktop = [Environment]::GetFolderPath('Desktop')
$sh = New-Object -ComObject WScript.Shell
$lnk = $sh.CreateShortcut((Join-Path $desktop 'orca智能体增加.lnk'))
$lnk.TargetPath = $pythonw
$lnk.Arguments = '"{0}"' -f $script
$lnk.WorkingDirectory = $here
$lnk.Description = '把智能体加进 Orca，或把 Orca 复原到某次操作之前'
$lnk.Save()
Write-Host "已创建快捷方式：$(Join-Path $desktop 'orca智能体增加.lnk')"
Write-Host "使用的是：$pythonw"
