#requires -Version 5.1
<#
.SYNOPSIS
    orca-agent-bridge 一键安装 / 修复。

.DESCRIPTION
    把「豆包」「WorkBuddy」「千问办公」接成 Orca 原生聊天智能体的全部手工步骤收成一条命令：

      1. 探测环境（Python / Node / csc / Orca / 豆包 / WorkBuddy / 千问办公）
      2. 部署桥脚本并按实际路径改写（含桌面工具「orca智能体增加」用到的脚本）
      3. 编译 stdio 垫片到 %APPDATA%\npm
      4. 设置 WorkBuddy 调试端口环境变量
      5. 给 Orca 打补丁（解包 → 补丁 → 重打包 → 修 unpacked 头）
      6. 重启 Orca
      7. 在桌面创建「orca智能体增加」的快捷方式（已有则不动）
      8. 自检

    把豆包、千问办公加进 Orca 的智能体下拉框，装完后在桌面工具「orca智能体增加」里点「加入 / 卸载」即可。

    幂等：已经打过补丁的部分会 skip；Orca 无需改动时不会重启它。

.EXAMPLE
    .\install.cmd
    双击或用 CMD 跑都行（内部用系统自带的 Windows PowerShell）。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -DryRun
    只探测和报告要做什么，不写任何文件、不杀进程。

.EXAMPLE
    .\install.cmd -Doctor
    只体检，不安装。
#>
[CmdletBinding()]
param(
    [string]$DeployRoot = 'D:\Tools',
    [switch]$SkipDoubao,
    [switch]$SkipWorkBuddy,
    [switch]$SkipQwenwork,
    [switch]$SkipOrca,
    [switch]$NoRestart,
    [switch]$DryRun,
    [switch]$Doctor
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
try {
    # 让 python 的输出按 UTF-8 进来，5.1 默认按 OEM 码页读会乱码
    $env:PYTHONIOENCODING = 'utf-8'
    $OutputEncoding = New-Object System.Text.UTF8Encoding $false
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
} catch { }
$script:Fail = 0
$script:Warn = 0
$script:Repo = $PSScriptRoot
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'

function Step($t) { Write-Host ""; Write-Host "== $t ==" -ForegroundColor Cyan }
function Ok($t)   { Write-Host "  [ok]   $t" -ForegroundColor Green }
function Skip($t) { Write-Host "  [skip] $t" -ForegroundColor DarkGray }
function Warn($t) { Write-Host "  [warn] $t" -ForegroundColor Yellow; $script:Warn++ }
function Bad($t)  { Write-Host "  [fail] $t" -ForegroundColor Red;    $script:Fail++ }

function Find-First {
    param([string[]]$Candidates)
    foreach ($c in $Candidates) {
        if ($c -and (Test-Path -LiteralPath $c)) { return (Resolve-Path -LiteralPath $c).Path }
    }
    return $null
}

function Get-LatestWorkBuddyMjs {
    $bases = @('D:\App\WorkBuddy\versions', "$env:LOCALAPPDATA\Programs\WorkBuddy\versions")
    foreach ($b in $bases) {
        if (-not (Test-Path -LiteralPath $b)) { continue }
        $hit = Get-ChildItem -LiteralPath $b -Directory -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending |
            ForEach-Object {
                Join-Path $_.FullName 'resources\app.asar.unpacked\cli\dist\codebuddy-lite-wb.mjs'
            } |
            Where-Object { Test-Path -LiteralPath $_ } |
            Select-Object -First 1
        if ($hit) { return $hit }
    }
    return $null
}

function Get-LatestWorkBuddyNode {
    $b = "$env:USERPROFILE\.workbuddy\binaries\node\versions"
    if (-not (Test-Path -LiteralPath $b)) { return $null }
    return Get-ChildItem -LiteralPath $b -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending |
        ForEach-Object { Join-Path $_.FullName 'node.exe' } |
        Where-Object { Test-Path -LiteralPath $_ } |
        Select-Object -First 1
}

# ------------------------------------------------------------------ 探测
Step '环境探测'

$Python = Find-First @(
    $env:DOUBAO_PYTHON,
    (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
    (Get-ChildItem "$env:LOCALAPPDATA\Programs\Python" -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending |
        ForEach-Object { Join-Path $_.FullName 'python.exe' } | Select-Object -First 1),
    (Get-Command python -ErrorAction SilentlyContinue).Source
)
if ($Python) { Ok "Python  $Python  ($((& $Python -V 2>&1)))" } else { Bad 'Python 3.x 未找到（DOUBAO_PYTHON 可指定）' }

$Node = Find-First @($env:NODE_EXE, (Get-LatestWorkBuddyNode), "$env:ProgramFiles\nodejs\node.exe")
if ($Node) { Ok "Node    $Node  ($((& $Node -v 2>&1)))" } else { Warn 'Node 未找到：补丁的语法校验会跳过（不影响主流程）' }

$Csc = Find-First @(
    (Get-ChildItem "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe" -ErrorAction SilentlyContinue | Select-Object -First 1).FullName,
    (Get-ChildItem "C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe" -ErrorAction SilentlyContinue | Select-Object -First 1).FullName
)
if ($Csc) { Ok "csc     $Csc" } else { Bad '找不到 .NET Framework 的 csc.exe，无法编译垫片' }

$OrcaRes = Find-First @(
    "$env:LOCALAPPDATA\Programs\orca\resources",
    "C:\Program Files\Orca\resources"
)
if ($OrcaRes -and (Test-Path (Join-Path $OrcaRes 'app.asar'))) { Ok "Orca    $OrcaRes" } else { Warn "Orca resources 未找到（-SkipOrca 可跳过补丁）"; $OrcaRes = $null }

$DoubaoExe = Find-First @('D:\doubao\app\Doubao.exe', 'D:\doubao\Doubao.exe',
    "$env:LOCALAPPDATA\Programs\doubao\Doubao.exe")
if ($DoubaoExe) { Ok "豆包    $DoubaoExe" } else { Warn '豆包 exe 未找到（DOUBAO_EXE 可指定）' }

$WbMjs = Get-LatestWorkBuddyMjs
$WbExe = Find-First @('D:\App\WorkBuddy\WorkBuddy.exe', "$env:LOCALAPPDATA\Programs\WorkBuddy\WorkBuddy.exe")
if ($WbMjs) { Ok "行家 CLI $WbMjs" } else { Warn 'WorkBuddy CLI 未找到（只有 codebuddy.cmd 的兜底分支需要它）' }
if ($WbExe) { Ok "WorkBuddy $WbExe" } else { Warn 'WorkBuddy 主程序未找到' }

$QwLauncher = Find-First @("$env:ProgramFiles\QwenWorkCN\Launcher.exe")
if ($QwLauncher) { Ok "千问办公 $QwLauncher" } else { Warn '千问办公未找到（不影响其他部分；装好千问办公后重跑一次即可）' }

if ($Doctor) {
    Step '运行时状态'
    foreach ($p in 9222, 9223, 9225) {
        try {
            $r = Invoke-RestMethod "http://127.0.0.1:$p/json/version" -TimeoutSec 4
            Ok "CDP $p 在线  $($r.Browser -replace '\s+', ' ')"
        } catch { Warn "CDP $p 不通" }
    }
    foreach ($pair in @(
        @{ n = '豆包桥'; p = "$DeployRoot\doubao-agent\doubao_acp.py" },
        @{ n = 'WorkBuddy 桥'; p = "$DeployRoot\wb-agent\wb_acp.py" },
        @{ n = '千问办公桥'; p = "$DeployRoot\qw-office\qw_acp.py" })) {
        if ((Test-Path -LiteralPath $pair.p) -and $Python) {
            # 先把输出收完再取第一行：直接接「Select-Object -First 1」会在 PowerShell 5.1 下提前结束进程，退出码变成 -1
            $all = @(& $Python $pair.p --version 2>&1); $rc = $LASTEXITCODE
            $v = $all | Select-Object -First 1
            if ($rc -eq 0) { Ok "$($pair.n) 可执行  $v" } else { Bad "$($pair.n) 启动失败: $v" }
        } else { Warn "$($pair.n) 未部署" }
    }
    $ps = Get-Process Orca -ErrorAction SilentlyContinue
    if ($ps) { Ok "Orca 运行中（$($ps.Count) 个进程）" } else { Warn 'Orca 未运行' }
    Write-Host ""
    Write-Host "体检结束：fail=$script:Fail warn=$script:Warn"
    exit ([int]($script:Fail -gt 0))
}

# ---- 运行时依赖：psutil（orca_send.py 注入身份、bot 之间发消息要用）----
if ($Python) {
    & $Python -c "import psutil" 2>$null
    if ($LASTEXITCODE -eq 0) {
        Ok 'psutil  已安装（bot 之间可发消息）'
    } elseif ($DryRun) {
        Warn 'psutil  未安装（bot 之间发消息会失败）；DryRun 不安装'
    } else {
        Warn 'psutil  未安装，尝试用 pip 装…'
        $out = @(& $Python -m pip install --quiet --disable-pip-version-check psutil 2>&1)
        & $Python -c "import psutil" 2>$null
        if ($LASTEXITCODE -eq 0) { Ok 'psutil  安装成功' }
        else { Warn ('psutil  安装失败：' + (($out | Select-Object -Last 1) -replace "`r?`n", ' ') + ' —— 可手动 pip install psutil') }
    }
}

# ---- PATH：垫片目录必须在 PATH 里，否则 Orca 找不到 doubao.exe / qwenwork.exe ----
$npmBin  = Join-Path $env:APPDATA 'npm'
$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if (($env:Path -split ';') -contains $npmBin) {
    Ok "PATH    已包含 $npmBin"
} elseif ($userPath -and (($userPath -split ';') -contains $npmBin)) {
    Warn "PATH    用户变量已含 $npmBin，但当前进程没生效 —— 重开终端/重启 Orca 即可"
} elseif ($DryRun) {
    Warn "PATH    不含 $npmBin（DryRun 不改）"
} else {
    $newPath = if ([string]::IsNullOrWhiteSpace($userPath)) { $npmBin } else { ($userPath.TrimEnd(';') + ';' + $npmBin) }
    [Environment]::SetEnvironmentVariable('Path', $newPath, 'User')
    $env:Path = $env:Path.TrimEnd(';') + ';' + $npmBin
    Ok "PATH    已把 $npmBin 追加到用户 PATH（新开终端/重启 Orca 生效）"
}

# ---- 端口：被别的程序、或「幽灵监听」占着，现在就说，别等装完才发现 ----
foreach ($p in 9222, 9223, 9225) {
    $listen = (@(netstat -ano | Select-String (':' + $p + '\s.*LISTENING'))).Count -gt 0
    $answers = $false
    try { $null = Invoke-RestMethod "http://127.0.0.1:$p/json/version" -TimeoutSec 3; $answers = $true } catch { }
    if ($answers) {
        Ok "端口 $p   已有应用带调试端口在跑（正常）"
    } elseif ($listen) {
        Warn "端口 $p   被占用但不应答 CDP（可能是幽灵监听）—— 换端口：qwenwork\switch_cdp_port.ps1 -Port 9225"
    } else {
        Skip "端口 $p   空闲"
    }
}

if ($script:Fail -gt 0) {
    Write-Host ""
    Write-Host '前置条件不满足，先解决上面标红项。' -ForegroundColor Red
    exit 1
}

if ($DryRun) { Write-Host ""; Write-Host '（DryRun：以下只报告，不落盘）' -ForegroundColor DarkGray }

# ------------------------------------------------------------------ 部署
Step '部署桥脚本'

$layout = @(
    @{ src = 'doubao\doubao_acp.py';        dst = 'doubao-agent\doubao_acp.py' }
    @{ src = 'bridge_common.py';            dst = 'doubao-agent\bridge_common.py' }
    @{ src = 'doubao\session_core.py';      dst = 'doubao-agent\session_core.py' }
    @{ src = 'bridge\__init__.py';          dst = 'doubao-agent\bridge\__init__.py' }
    @{ src = 'bridge\orca_mail.py';         dst = 'doubao-agent\bridge\orca_mail.py' }
    @{ src = 'bridge\store.py';             dst = 'doubao-agent\bridge\store.py' }
    @{ src = 'doubao\test_acp.py';          dst = 'doubao-agent\test_acp.py' }
    @{ src = 'doubao\doubao_shim.cs';       dst = 'doubao-agent\doubao_shim.cs' }
    @{ src = 'doubao\dbask.py';             dst = 'db\v2\dbask.py' }
    @{ src = 'doubao\dbmodel.py';           dst = 'db\v2\dbmodel.py' }
    @{ src = 'doubao\session_core.py';      dst = 'db\v2\session_core.py' }
    @{ src = 'bridge_common.py';            dst = 'db\v2\bridge_common.py' }
    @{ src = 'bridge\__init__.py';          dst = 'db\v2\bridge\__init__.py' }
    @{ src = 'bridge\orca_mail.py';         dst = 'db\v2\bridge\orca_mail.py' }
    @{ src = 'bridge\store.py';             dst = 'db\v2\bridge\store.py' }
    @{ src = 'doubao\dom.json';             dst = 'db\v2\dom.json' }
    @{ src = 'doubao\setmode.ps1';          dst = 'db\v2\setmode.ps1' }
    @{ src = 'doubao\doubao_icon_datauri.txt'; dst = 'doubao-agent\doubao_icon_datauri.txt' }
    @{ src = 'qwenwork\qw_acp.py';          dst = 'qw-office\qw_acp.py' }
    @{ src = 'bridge_common.py';            dst = 'qw-office\bridge_common.py' }
    @{ src = 'qwenwork\qwask.py';           dst = 'qw-office\qwask.py' }
    @{ src = 'qwenwork\qwenwork_shim.cs';   dst = 'qw-office\qwenwork_shim.cs' }
    @{ src = 'qwenwork\qwenwork_icon_datauri.txt'; dst = 'qw-office\qwenwork_icon_datauri.txt' }
    @{ src = 'workbuddy\wb_acp.py';         dst = 'wb-agent\wb_acp.py' }
    @{ src = 'bridge_common.py';            dst = 'wb-agent\bridge_common.py' }
    @{ src = 'workbuddy\wb_shim.cs';        dst = 'wb-agent\wb_shim.cs' }
    @{ src = 'workbuddy\test_wb_acp.py';    dst = 'wb-agent\test_wb_acp.py' }
    @{ src = 'workbuddy\test_wb_local.py';  dst = 'wb-agent\test_wb_local.py' }
    @{ src = 'workbuddy\wbask.py';          dst = 'wb\wbask.py' }
    @{ src = 'workbuddy\wbmodel.py';        dst = 'wb\wbmodel.py' }
    @{ src = 'orca\v14290\repack_asar.py';         dst = 'orca\repack_asar.py' }
    # Orca 1.4.299 起：从同一版本的原版副本登记独立条目（加入、移除、卸载共用）
    @{ src = 'orca\orca_chain_14299.py';     dst = 'orca\orca_chain_14299.py' }
    @{ src = 'orca\inject_agent_14299.py';   dst = 'orca\inject_agent_14299.py' }
    @{ src = 'orca\repack_asar_14299.py';    dst = 'orca\repack_asar_14299.py' }
    @{ src = 'orca\verify_asar_14299.py';    dst = 'orca\verify_asar_14299.py' }
    @{ src = 'orca\check_js_syntax.py';      dst = 'orca\check_js_syntax.py' }
    @{ src = 'workbuddy\workbuddy_icon_datauri.txt'; dst = 'wb-agent\workbuddy_icon_datauri.txt' }
    @{ src = 'orca\v14290\verify_asar.py';         dst = 'orca\verify_asar.py' }
    @{ src = 'orca\v14290\fix_unpacked_header.py'; dst = 'orca\fix_unpacked_header.py' }
    @{ src = 'orca\v14290\extract_asar.py';        dst = 'orca\extract_asar.py' }
    @{ src = 'orca\v14290\patch_orca.py';          dst = 'orca\patch_orca.py' }
    @{ src = 'orca\restart-orca.ps1';       dst = 'orca\restart-orca.ps1' }
    # 桌面工具「orca智能体增加」用到的脚本：扫描、加入、卸载、备份与复原
    @{ src = 'orca\agent_adder.py';         dst = 'orca\agent_adder.py' }
    @{ src = 'orca\clone_doubao.py';        dst = 'orca\clone_doubao.py' }
    @{ src = 'orca\v14290\add_agent.py';           dst = 'orca\add_agent.py' }
    @{ src = 'orca\v14290\inject_agent.py';        dst = 'orca\inject_agent.py' }
    @{ src = 'orca\backups.py';             dst = 'orca\backups.py' }
    @{ src = 'orca\v14290\uninstall_agent.py';     dst = 'orca\uninstall_agent.py' }
    @{ src = 'orca\v14290\restore_chain.py';       dst = 'orca\restore_chain.py' }
    @{ src = 'orca\v14290\restore_doubao.py';      dst = 'orca\restore_doubao.py' }
    @{ src = 'orca\v14290\inject_doubao.py';       dst = 'orca\inject_doubao.py' }
    @{ src = 'orca\make_desktop_shortcut.ps1'; dst = 'orca\make_desktop_shortcut.ps1' }
    # 运维脚本：看门狗、保活、停摆判据、重启、查重桥
    @{ src = 'tools\watchdog.ps1';          dst = 'tools\watchdog.ps1' }
    @{ src = 'tools\watchdog.vbs';          dst = 'tools\watchdog.vbs' }
    @{ src = 'tools\server_keepalive.ps1';  dst = 'tools\server_keepalive.ps1' }
    @{ src = 'tools\server_keepalive.vbs';  dst = 'tools\server_keepalive.vbs' }
    @{ src = 'tools\stall_judge.py';        dst = 'tools\stall_judge.py' }
    @{ src = 'tools\restart_server.ps1';    dst = 'tools\restart_server.ps1' }
    @{ src = 'tools\bridge_doctor.ps1';     dst = 'tools\bridge_doctor.ps1' }
    @{ src = 'tools\install_tasks.ps1';     dst = 'tools\install_tasks.ps1' }
    @{ src = 'tools\deploy_check.ps1';    dst = 'tools\deploy_check.ps1' }
    # 机器人之间发消息的工具（加急、打断靠它立刻送达）和「会话编号 → 机器人名字」对照表脚本
    @{ src = 'tools\orca_send.py';        dst = 'orca-env\orca_send.py' }
    @{ src = 'tools\orca_senders.py';     dst = 'orca-env\orca_senders.py' }
    @{ src = 'tools\who_sent.py';       dst = 'orca-env\who_sent.py' }
    @{ src = 'tools\bot_send.py';        dst = 'orca-env\bot_send.py' }
    # 给新建的机器人补人设的计划任务（OrcaBotPersona）用的脚本
    @{ src = 'tools\ensure_persona.py';    dst = 'tools\ensure_persona.py' }
@{ src = 'tools\queue_dispatch.py';    dst = 'tools\queue_dispatch.py' }
)

# 旧路径 -> 新路径（长串优先，避免 wb 抢在 wb-agent 前面）
$pathMap = [ordered]@{
    'D:\Tools\doubao-agent' = (Join-Path $DeployRoot 'doubao-agent')
    'D:\Tools\wb-agent'     = (Join-Path $DeployRoot 'wb-agent')
    'D:\Tools\qw-office'    = (Join-Path $DeployRoot 'qw-office')
    'D:\Tools\db\v2'        = (Join-Path $DeployRoot 'db\v2')
    'D:\Tools\db'           = (Join-Path $DeployRoot 'db')
    'D:\Tools\orca'         = (Join-Path $DeployRoot 'orca')
    'D:\Tools\wb'           = (Join-Path $DeployRoot 'wb')
}

function Rewrite-TextPaths {
    param([string]$File)
    # 只改写程序和配置文件；图标这类文本文件原样复制
    if ($File -notmatch '\.(py|cs|ps1|json)$') { return $false }
    $bytes = [IO.File]::ReadAllBytes($File)
    $hadBom = ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)
    $orig = [IO.File]::ReadAllText($File, [Text.UTF8Encoding]::new($false))
    $t = $orig
    foreach ($k in $pathMap.Keys) { $t = $t.Replace($k, $pathMap[$k]) }
    if ($DoubaoExe) {
        $t = $t.Replace('D:\doubao\app\Doubao.exe', $DoubaoExe)
        $t = $t.Replace('D:\doubao\app', (Split-Path $DoubaoExe))
    }
    if ($WbMjs) {
        $t = $t.Replace('D:\App\WorkBuddy\versions\5.12.3\resources\app.asar.unpacked\cli\dist\codebuddy-lite-wb.mjs', $WbMjs)
    }
    if ($t -ne $orig) {
        # 原文件带 BOM 的照样带上：Windows PowerShell 5.1 读不带 BOM 的中文脚本会乱码
        if (-not $DryRun) { [IO.File]::WriteAllText($File, $t, [Text.UTF8Encoding]::new($hadBom)) }
        return $true
    }
    return $false
}

$deployed = 0; $rewritten = 0
foreach ($item in $layout) {
    $src = Join-Path $script:Repo $item.src
    if ($SkipQwenwork -and $item.src -like 'qwenwork\*') { continue }
    if (-not (Test-Path -LiteralPath $src)) { Bad "仓库缺文件：$($item.src)"; continue }
    $dst = Join-Path $DeployRoot $item.dst
    if ($DryRun) { $deployed++; continue }
    $dir = Split-Path $dst
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    Copy-Item -LiteralPath $src -Destination $dst -Force
    if (Rewrite-TextPaths -File $dst) { $rewritten++ }
    $deployed++
}
Ok "部署 $deployed 个文件到 $DeployRoot$(if($rewritten){"（$rewritten 个按实际路径改写）"}else{'（路径无需改写）'})"

# 两个 .bat / .cmd 由安装器生成，避免 GBK 编码在复制中乱码
if (-not $SkipDoubao -and $DoubaoExe) {
    $bat = Join-Path $DeployRoot 'db\v2\start_doubao_cdp.bat'
    $body = "@echo off`r`nrem Start Doubao with CDP port (Orca's Doubao agent needs it).`r`nstart `"`" `"$DoubaoExe`" --remote-debugging-port=9222`r`n"
    if (-not $DryRun) { [IO.File]::WriteAllText($bat, $body, [Text.Encoding]::GetEncoding(936)) }
    Ok "生成 start_doubao_cdp.bat"
}

if (-not $SkipWorkBuddy -and $WbMjs) {
    $cmd = Join-Path $DeployRoot 'wb-agent\codebuddy.cmd'
    $lines = @(
        '@echo off',
        'rem Orca ACP entry: --acp is served by wb_acp.py, everything else goes to the real CLI.',
        'if "%~1"=="--acp" goto bridge',
        'if "%~1"=="--acp-transport" goto bridge',
        'if "%~2"=="--acp" goto bridge',
        "`"$Node`" `"$WbMjs`" %*",
        'exit /b %errorlevel%',
        ':bridge',
        "`"$Python`" `"$(Join-Path $DeployRoot 'wb-agent\wb_acp.py')`" %*",
        'exit /b %errorlevel%'
    )
    if (-not $DryRun) { [IO.File]::WriteAllText($cmd, ($lines -join "`r`n") + "`r`n", [Text.Encoding]::GetEncoding(936)) }
    Ok "生成 codebuddy.cmd"
}

# ------------------------------------------------------------------ 垫片
Step '编译 stdio 垫片'

$npmBin = Join-Path $env:APPDATA 'npm'
if (-not $DryRun -and -not (Test-Path -LiteralPath $npmBin)) { New-Item -ItemType Directory -Force -Path $npmBin | Out-Null }

foreach ($s in @(
    @{ name = 'doubao.exe';   src = "$DeployRoot\doubao-agent\doubao_shim.cs" }
    @{ name = 'codebuddy.exe'; src = "$DeployRoot\wb-agent\wb_shim.cs" }
    @{ name = 'qwenwork.exe';  src = "$DeployRoot\qw-office\qwenwork_shim.cs" })) {
    if ($SkipQwenwork -and $s.name -eq 'qwenwork.exe') { continue }
    $out = Join-Path $npmBin $s.name
    if ($DryRun) { Ok "将编译 $out"; continue }
    if (-not (Test-Path -LiteralPath $s.src)) { Bad "缺垫片源码 $($s.src)"; continue }
    & $Csc /nologo /target:exe "/out:$out" $s.src 2>&1 | Out-Null
    if (Test-Path -LiteralPath $out) { Ok "$($s.name) -> $out" } else { Bad "$($s.name) 编译失败" }
}

# WorkBuddy 的 npm shim 也放一份（Orca 解析 codebuddy 时会走这里）
if (-not $SkipWorkBuddy) {
    $cmdSrc = "$DeployRoot\wb-agent\codebuddy.cmd"
    $cmdDst = Join-Path $npmBin 'codebuddy.cmd'
    if (-not $DryRun -and (Test-Path -LiteralPath $cmdSrc)) {
        Copy-Item -LiteralPath $cmdSrc -Destination $cmdDst -Force
        Ok "codebuddy.cmd -> $cmdDst"
    }
}

# 千问办公的入口：只认 --acp，其余参数都转给 qw_acp.py。内容只用英文，避免 cmd 读中文出错
if (-not $SkipQwenwork) {
    $qwCmd = Join-Path $npmBin 'qwenwork.cmd'
    $qwLines = @(
        '@echo off',
        'rem Orca ACP entry for QwenWork: --acp is served by qw_acp.py.',
        'if "%~1"=="--acp" goto bridge',
        'if "%~1"=="--acp-transport" goto bridge',
        'if "%~2"=="--acp" goto bridge',
        'echo qwenwork: only --acp is supported (Orca bridge)',
        'exit /b 2',
        ':bridge',
        "`"$Python`" `"$(Join-Path $DeployRoot 'qw-office\qw_acp.py')`" %*",
        'exit /b %errorlevel%'
    )
    if ($DryRun) { Ok "将生成 $qwCmd" }
    else { [IO.File]::WriteAllText($qwCmd, ($qwLines -join "`r`n") + "`r`n", [Text.Encoding]::GetEncoding(936)); Ok "qwenwork.cmd -> $qwCmd" }
}

# 桌面工具的快捷方式：已经有同名的不动
Step '桌面工具快捷方式'
$lnkPath = Join-Path ([Environment]::GetFolderPath('Desktop')) 'orca智能体增加.lnk'
if (Test-Path -LiteralPath $lnkPath) {
    Skip "已存在，不改动：$lnkPath"
} elseif ($DryRun) {
    Ok "将创建 $lnkPath"
} else {
    $mkPS = Join-Path $DeployRoot 'orca\make_desktop_shortcut.ps1'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $mkPS 2>&1 | ForEach-Object { Write-Host "  $_" }
    if (Test-Path -LiteralPath $lnkPath) { Ok '已创建桌面快捷方式「orca智能体增加」' }
    else { Warn '桌面快捷方式没有创建成功：可以手动运行 orca\make_desktop_shortcut.ps1（见安装说明）' }
}

# ------------------------------------------------------------------ 环境变量
Step '运行参数'

if (-not $SkipWorkBuddy) {
    $cur = [Environment]::GetEnvironmentVariable('WORKBUDDY_REMOTE_DEBUGGING_PORT', 'User')
    if ($cur -eq '9223') {
        Skip 'WORKBUDDY_REMOTE_DEBUGGING_PORT 已是 9223'
    } elseif ($DryRun) {
        Ok '将设置 WORKBUDDY_REMOTE_DEBUGGING_PORT=9223'
    } else {
        [Environment]::SetEnvironmentVariable('WORKBUDDY_REMOTE_DEBUGGING_PORT', '9223', 'User')
        $sig = '[DllImport("user32.dll")] public static extern IntPtr SendMessageTimeout(IntPtr hWnd, uint Msg, UIntPtr wParam, string lParam, uint fuFlags, uint uTimeout, out UIntPtr lpdwResult);'
        $t = Add-Type -MemberDefinition $sig -Name 'Win32Env' -Namespace 'Bridge' -PassThru
        $r = [UIntPtr]::Zero
        [void]$t::SendMessageTimeout([IntPtr]0xffff, 0x1A, [UIntPtr]::Zero, 'Environment', 2, 3000, [ref]$r)
        Ok 'WORKBUDDY_REMOTE_DEBUGGING_PORT=9223（已广播）'
    }
}

# ------------------------------------------------------------------ Orca 补丁
if ($SkipOrca -or -not $OrcaRes) {
    Step 'Orca 补丁（跳过）'
} else {
    Step 'Orca 补丁'

    $packedDir = Join-Path $DeployRoot 'orca\asar_packed'
    $extractPy = Join-Path $DeployRoot 'orca\extract_asar.py'
    $patchPy = Join-Path $DeployRoot 'orca\patch_orca.py'
    $repackPy = Join-Path $DeployRoot 'orca\repack_asar.py'
    $fixPy = Join-Path $DeployRoot 'orca\fix_unpacked_header.py'
    $chainPy = Join-Path $DeployRoot 'orca\orca_chain_14299.py'

    # Orca 1.4.299 起智能体条目的登记位置变了，旧锚点对不上：改走 orca_chain_14299.py
    $layout = ''
    if (Test-Path -LiteralPath $chainPy) { $layout = (& $Python $chainPy list 2>&1 | Out-String) }
    if ($layout -match '是 1\.4\.299 的写法') {
        if ($layout -match '名单里的后加条目：[^\r\n]*\bdoubao\b') {
            Skip 'Orca 侧补丁均已生效（豆包已在名单里），无需重打包'
        } elseif ($DryRun) {
            Ok '将执行：orca_chain_14299.py add --id doubao（留原版副本 → 登记 → 重打包 → 核对 → 重启 Orca）'
        } else {
            & $Python $chainPy add --id doubao 2>&1 | ForEach-Object { Write-Host "  $_" }
            if ($LASTEXITCODE -eq 0) { Ok '豆包条目已登记（独立条目）' } else { Bad "登记没有完成（rc=$LASTEXITCODE），Orca 按原样保留" }
        }
        Write-Host '  千问办公、WorkBuddy 不在这里自动加：需要时用桌面工具「orca智能体增加」加入。'
    } elseif ($layout -and $layout -notmatch '不是 1\.4\.299 的写法') {
        Warn '认不出 Orca 的写法，跳过 Orca 补丁（未改动 Orca）'
    } else {
    if (-not (Test-Path -LiteralPath (Join-Path $packedDir 'out\main'))) {
        if ($DryRun) { Ok "将解包 app.asar 到 $packedDir" }
        else {
            & $Python $extractPy --out $packedDir --only out/main --only out/shared 2>&1 | Select-Object -Last 2
            if (Test-Path -LiteralPath (Join-Path $packedDir 'out\main')) { Ok 'asar 已解包' } else { Bad 'asar 解包失败' }
        }
    } else {
        Skip "asar_packed 已存在（$packedDir）"
    }

    # 先 dry-run 判断到底要不要动 Orca
    $probe = & $Python $patchPy --packed-dir $packedDir --dry-run 2>&1
    $probe | Where-Object { $_ -match '^\s*\[' } | ForEach-Object { Write-Host "  $_" }
    $pendingLine = ($probe | Where-Object { $_ -match '^PENDING=(\d+)' } | Select-Object -Last 1)
    if ($pendingLine -and $pendingLine -match '^PENDING=(\d+)') { $needed = [int]$Matches[1] } else { $needed = 0 }
    $blocked = @($probe | Where-Object { $_ -match '\[FAIL\]' }).Count

    if ($blocked -gt 0) {
        Bad "补丁无法定位（$blocked 项），Orca 可能已大改版；未改动 Orca"
    } elseif ($needed -eq 0) {
        Skip 'Orca 侧补丁均已生效，无需重打包'
    } else {
        Ok "需要改动 $needed 处"
        if ($DryRun) {
            Ok '将执行：patch_orca → repack_asar → fix_unpacked_header → 重启 Orca'
        } else {
            $orcaRunning = @(Get-Process Orca -ErrorAction SilentlyContinue).Count -gt 0
            if ($orcaRunning) {
                Get-Process Orca -ErrorAction SilentlyContinue | ForEach-Object { try { $_.Kill() } catch {} }
                Start-Sleep -Seconds 4
                Ok '已结束 Orca（改 asar 必须关掉）'
            }
            & $Python $patchPy --packed-dir $packedDir 2>&1 |
                Where-Object { $_ -match '\[(ok|skip|warn|fail)\]|汇总' } | ForEach-Object { Write-Host "  $_" }
            $prc = $LASTEXITCODE

            if ($prc -eq 0) {
                & $Python $repackPy 2>&1 | Select-Object -Last 3 | ForEach-Object { Write-Host "  $_" }
                & $Python $fixPy 2>&1 | Select-Object -Last 3 | ForEach-Object { Write-Host "  $_" }
                Ok 'app.asar 已重打包'
                if (-not $NoRestart) {
                    $pwshExe = Join-Path $PSHOME 'pwsh.exe'
                    if (-not (Test-Path -LiteralPath $pwshExe)) { $pwshExe = (Get-Process -Id $PID).Path }
                    & $pwshExe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $DeployRoot 'orca\restart-orca.ps1') | Out-Null
                    Start-Sleep -Seconds 3
                    $n = @(Get-Process Orca -ErrorAction SilentlyContinue).Count
                    if ($n -gt 0) { Ok "Orca 已重启（$n 个进程）" } else { Bad 'Orca 启动后没有进程，检查 restart 日志' }
                }
            } else {
                Bad "补丁失败（rc=$prc），Orca 未改"
            }
        }
    }
    }
}

# ------------------------------------------------------------------ 自检
Step '自检'

if (-not $DryRun) {
    $apps = @{
        9222 = @{ name = '豆包'; proc = 'Doubao' }
        9223 = @{ name = 'WorkBuddy'; proc = 'WorkBuddy' }
    }
    foreach ($p in 9222, 9223) {
        try {
            Invoke-RestMethod "http://127.0.0.1:$p/json/version" -TimeoutSec 3 | Out-Null
            Ok "CDP $p 在线（$($apps[$p].name)）"
        } catch {
            $running = @(Get-Process $apps[$p].proc -ErrorAction SilentlyContinue).Count -gt 0
            if ($running) {
                Warn "$($apps[$p].name) 在跑，但没开 $p 端口 —— 关掉它再用带调试端口的方式启动（豆包用 start_doubao_cdp.bat；WorkBuddy 环境变量已设，重启即可）"
            } else {
                Warn "$($apps[$p].name) 没在运行，启动它之后这个端口就通"
            }
        }
    }
    foreach ($pair in @(
        @{ n = '豆包桥'; p = "$DeployRoot\doubao-agent\doubao_acp.py"; s = $SkipDoubao },
        @{ n = 'WorkBuddy 桥'; p = "$DeployRoot\wb-agent\wb_acp.py"; s = $SkipWorkBuddy },
        @{ n = '千问办公桥'; p = "$DeployRoot\qw-office\qw_acp.py"; s = $SkipQwenwork })) {
        if ($pair.s) { continue }
        if (Test-Path -LiteralPath $pair.p) {
            # 写法同上：先收完输出，再看退出码
            $all = @(& $Python $pair.p --version 2>&1); $rc = $LASTEXITCODE
            $v = $all | Select-Object -First 1
            if ($rc -eq 0) { Ok "$($pair.n) 可用（$v）" } else { Bad "$($pair.n) 启动失败: $v" }
        }
        # 发消息工具：装完就该在，机器人给别的机器人发消息要用它
        $sendPy = Join-Path $DeployRoot 'orca-env\orca_send.py'
        if (Test-Path -LiteralPath $sendPy) {
            $all = @(& $Python $sendPy --help 2>&1); $rc = $LASTEXITCODE
            if ($rc -eq 0) { Ok "发消息工具可用（$sendPy）" } else { Bad "发消息工具启动失败: $($all | Select-Object -Last 1)" }
        } else {
            Bad "缺少发消息工具：$sendPy（重跑安装即可补上）"
        }
        $botSendPy = Join-Path $DeployRoot 'orca-env\bot_send.py'
        if (Test-Path -LiteralPath $botSendPy) {
            $all = @(& $Python $botSendPy --help 2>&1); $rc = $LASTEXITCODE
            if ($rc -eq 0) { Ok "机器人互发署名入口可用（$botSendPy）" } else { Bad "机器人互发署名入口启动失败: $($all | Select-Object -Last 1)" }
        } else {
            Bad "缺少机器人互发署名入口：$botSendPy（重跑安装即可补上）"
        }
    }
    # 发件人名字对照表：Orca 开着就顺手生成/更新一次，省得新装后名字显示成「机器人 编号前8位」
    $sendersPy = Join-Path $DeployRoot 'orca-env\orca_senders.py'
    if (Test-Path -LiteralPath $sendersPy) {
        $all = @(& $Python $sendersPy 2>&1); $rc = $LASTEXITCODE
        if ($rc -eq 0) { Ok "发件人名字对照表已更新" } else { Warn "发件人名字对照表没生成（Orca 没开着？开 Orca 后再跑一次 python $sendersPy 即可）" }
    }
}

Write-Host ""
if ($script:Fail -gt 0) {
    Write-Host "完成，但有 $script:Fail 项失败 / $script:Warn 项警告。" -ForegroundColor Yellow
    Write-Host '重跑同一条命令即可继续修补（已生效的部分会 skip）。'
    exit 1
}
# 生成「自检.cmd」：把真实路径写进去，别人双击就行，不用替换任何占位符
try {
    $checkPs1 = Join-Path $DeployRoot 'tools\deploy_check.ps1'
    if (Test-Path $checkPs1) {
        $cmd = "@echo off`r`nchcp 65001 >nul`r`npowershell -ExecutionPolicy Bypass -NoProfile -File ""$checkPs1"" -DeployRoot ""$DeployRoot""`r`npause`r`n"
        $selfCmd = Join-Path $DeployRoot '自检.cmd'
        [IO.File]::WriteAllText($selfCmd, $cmd, (New-Object Text.UTF8Encoding($false)))
        Write-Host ("已生成自检脚本：" + $selfCmd) -ForegroundColor Green
        $desk = [Environment]::GetFolderPath('Desktop')
        if ($desk) {
            $dc = Join-Path $desk '自检.cmd'
            [IO.File]::WriteAllText($dc, $cmd, (New-Object Text.UTF8Encoding($false)))
            Write-Host ("桌面也放了一份：" + $dc) -ForegroundColor Green
        }
    }
} catch { Write-Host ("生成自检.cmd 失败：" + $_.Exception.Message) -ForegroundColor Yellow }

Write-Host "完成：fail=0 warn=$script:Warn" -ForegroundColor Green
Write-Host ''
Write-Host '下一步：打开桌面上的「orca智能体增加」，选中豆包或千问办公，点「加入 / 卸载」，把它们加进 Orca 的智能体下拉框。'
exit 0
