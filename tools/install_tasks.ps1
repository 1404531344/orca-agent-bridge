<#
.SYNOPSIS
  注册本项目需要的计划任务（别人部署后跑一次即可）。

.DESCRIPTION
  五个任务，全部用 pythonw/wscript 启动，无黑框：
    Cave2-Watchdog        5 分钟   应用/端口/落盘硬故障
    Cave2-ServerKeepalive 1 分钟   8770 探活与拉起
    Cave2-StallJudge      5 分钟   桥假运行 / 没人派活 / 告警冷却
    Cave2-QueueDispatch   2 分钟   扫队列派「待领」（需要 queue_dispatch.py）
    OrcaBotPersona        5 分钟   新 bot 补 SOUL.md

.EXAMPLE
  .\install_tasks.ps1                     # 用默认 DeployRoot
  .\install_tasks.ps1 -DeployRoot D:\Tools -Root D:\WorkBuddy\xxx
  .\install_tasks.ps1 -Remove             # 卸掉这五个任务
#>
param(
    [string]$DeployRoot = 'D:\Tools',
    [string]$Root = 'D:\WorkBuddy\2026-12-04-03-20-16',
    [string]$Python = '',   # 留空时自动查找
    [switch]$Remove
)
# 没指定 Python 时自动找：PATH 上的 python.exe，找不到再问 py 启动器
if (-not $Python) {
    # 先问系统的 Python 启动器（它指向用户自己装的那一套），再退回到命令行里能直接调用的 python.exe
    $pyFound = [string](@(& py -3 -c "import sys; print(sys.executable)" 2>$null)[0])
    if (-not $pyFound) { $pyFound = (Get-Command python.exe -ErrorAction SilentlyContinue).Source }
    if (-not $pyFound) { Write-Host '找不到 Python：请用 -Python 指定 python.exe 的位置'; exit 1 }
    # 要在后台不弹窗口地跑，优先用同目录下的 pythonw.exe
    $pyw = Join-Path (Split-Path $pyFound) 'pythonw.exe'
    $Python = if (Test-Path -LiteralPath $pyw) { $pyw } else { $pyFound }
}


$ErrorActionPreference = 'Continue'
$tools = Join-Path $DeployRoot 'tools'

$tasks = @(
    @{ Name = 'Cave2-Watchdog';        Min = 5;  Exe = 'wscript.exe'; Args = '"' + (Join-Path $tools 'watchdog.vbs') + '"' }
    @{ Name = 'Cave2-ServerKeepalive'; Min = 1;  Exe = 'wscript.exe'; Args = '"' + (Join-Path $tools 'server_keepalive.vbs') + '"' }
    @{ Name = 'Cave2-StallJudge';      Min = 5;  Exe = $Python;       Args = '"' + (Join-Path $tools 'stall_judge.py') + '" --root "' + $Root + '"' }
    @{ Name = 'Cave2-QueueDispatch';   Min = 2;  Exe = $Python;       Args = '"' + (Join-Path $tools 'queue_dispatch.py') + '"' }
    @{ Name = 'OrcaBotPersona';        Min = 5;  Exe = $Python;       Args = '"' + (Join-Path $tools 'ensure_persona.py') + '"' }
)

foreach ($t in $tasks) {
    if ($Remove) {
        schtasks /Delete /TN $t.Name /F 2>$null | Out-Null
        "REMOVED " + $t.Name
        continue
    }
    $tr = '"' + $t.Exe + '" ' + $t.Args
    $out = schtasks /Create /TN $t.Name /SC MINUTE /MO $t.Min /TR $tr /F 2>&1
    if ($LASTEXITCODE -eq 0) { "OK      " + $t.Name + "  (每 " + $t.Min + " 分钟)" }
    elseif (($out -join ' ') -match 'denied|拒绝访问') { "SKIP    " + $t.Name + " : 已有同名任务，当前权限改不了，保持原样" }
    else { "FAIL    " + $t.Name + " : " + ($out -join ' ') }
}

if (-not $Remove) {
    ""
    "核对：schtasks /Query /TN Cave2-StallJudge /V /FO LIST"
    "挂起看门狗（不判定）：New-Item -ItemType File -Force (Join-Path '" + $Root + "' 'reports\.watchdog\paused')"
}