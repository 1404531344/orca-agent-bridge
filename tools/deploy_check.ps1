<#
.SYNOPSIS
  部署后一键自检：按脚本实际所在位置重新登记计划任务 → 判据引擎试跑 → 查重复桥 → 查三个应用能否连上。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File tools\deploy_check.ps1 -DeployRoot D:\Tools
  powershell -ExecutionPolicy Bypass -File tools\deploy_check.ps1 -DeployRoot D:\Tools -Root D:\WorkBuddy\xxx -SkipTasks
#>
param(
    [string]$DeployRoot = 'D:\Tools',
    [string]$Root = 'D:\WorkBuddy\2026-12-04-03-20-16',
    [string]$Python = '',   # 留空时自动查找
    [switch]$SkipTasks
)
# 没指定 Python 时自动找：PATH 上的 python.exe，找不到再问 py 启动器
if (-not $Python) {
    # 先问系统的 Python 启动器（它指向用户自己装的那一套），再退回到命令行里能直接调用的 python.exe
    $pyFound = [string](@(& py -3 -c "import sys; print(sys.executable)" 2>$null)[0])
    if (-not $pyFound) { $pyFound = (Get-Command python.exe -ErrorAction SilentlyContinue).Source }
    if (-not $pyFound) { Write-Host '找不到 Python：请用 -Python 指定 python.exe 的位置'; exit 1 }
    $Python = $pyFound
}


$ErrorActionPreference = 'Continue'
# 脚本位置优先：<部署目录>\tools 里有脚本就用它，否则用本脚本自己所在的目录
$tools = Join-Path $DeployRoot 'tools'
if (-not (Test-Path (Join-Path $tools 'stall_judge.py'))) {
    $tools = Split-Path -Parent $PSCommandPath
}
# 登记计划任务时按脚本实际所在的位置写路径。不能直接用 $DeployRoot：
# 那样会把任务指到一个不存在的目录，之后每分钟弹一次「无法找到脚本文件」（12-09 踩过）。
$taskRoot = Split-Path -Parent $tools
$fail = 0

function Section($t) { ""; "=== $t ===" }

Section '1/4 计划任务'
if ($SkipTasks) {
    "SKIP（-SkipTasks）"
} else {
    $it = Join-Path $tools 'install_tasks.ps1'
    if (Test-Path $it) {
        $tOut = @(& powershell -ExecutionPolicy Bypass -File $it -DeployRoot $taskRoot -Root $Root 2>&1 | ForEach-Object { "$_" })
        $tOut | ForEach-Object { if ($_ -match '^FAIL') { Write-Host $_ -ForegroundColor Red } else { $_ } }
        if ($LASTEXITCODE -ne 0 -or @($tOut | Where-Object { $_ -match '^FAIL' }).Count -gt 0) { $fail++ }
    } else {
        "FAIL 找不到 $it"
        $fail++
    }
}

Section '2/4 判据引擎（dry-run）'
$sj = Join-Path $tools 'stall_judge.py'
if (Test-Path $sj) {
    & $Python $sj --root $Root --dry-run
    if ($LASTEXITCODE -ne 0) { $fail++ }
} else {
    "FAIL 找不到 $sj"
    $fail++
}

Section '3/4 重复桥'
$bd = Join-Path $tools 'bridge_doctor.ps1'
if (Test-Path $bd) {
    $out = (& powershell -ExecutionPolicy Bypass -File $bd 2>&1) -join ' '
    $out
    if ($out -match 'DUPLICATE_BRIDGES=(\d+)') { if ([int]$Matches[1] -gt 0) { "WARN 发现 " + $Matches[1] + " 个孤儿桥/同父重复桥，按提示加 -Fix 清理" } else { "OK 没有孤儿桥或同父重复桥" } }
} else {
    "WARN 找不到 $bd（没装 Orca 桥可忽略）"
}

Section '4/4 豆包、WorkBuddy、千问办公能不能连上'
# 用桌面工具「orca智能体增加」同一份自检（只读）：一个应用一行，红色的需要处理
$adder = Join-Path $DeployRoot 'orca\agent_adder.py'
if (-not (Test-Path -LiteralPath $adder)) { $adder = Join-Path (Split-Path -Parent $tools) 'orca\agent_adder.py' }
if (Test-Path -LiteralPath $adder) {
    $hout = @(& $Python $adder --health 2>&1 | ForEach-Object { "$_" })
    foreach ($line in $hout) {
        if ($line -match '^BAD') { Write-Host $line -ForegroundColor Red } else { $line }
    }
    if ($hout -match '^BAD') { $script:Warn++; "WARN 有应用没连上或桥日志有报错，见上面红色的行" }
} else {
    "SKIP 找不到 agent_adder.py（没装 Orca 桥可忽略）"
}

Section '结果'
if ($fail -eq 0) {
    "DEPLOY-CHECK OK"
    exit 0
}
"DEPLOY-CHECK FAIL ($fail 项)"
exit 1