# Keepalive for the private game server on port 8770.  v3 (2026-12-08, #16)
#
# 版本沿革：
#   v1 (备份 server_keepalive.ps1.1D88DE80.bak): 命中 2 次才拉、拉起后不管、进程假活当健康、永不 kill。
#   v2: 失败即拉 + 重试 3 次 + 假活 3 次重启，但计划任务最小重复间隔是 1 分钟，
#       达不到「10 秒探一次」。
#   v3: 任务每分钟拉起一次，每次进来先按 10 秒节奏探 -ProbeEverySec 秒（默认 55 秒 = 6 轮），
#       单轮超时由任务 ExecutionTimeLimit=PT2M 兜底。实际探头间隔 ≈10 秒。
#
# 单轮逻辑：
#   1. 8770 LISTEN                         -> OK, 计数清零, exit 0
#   2. 无 LISTEN 但有 server.py 进程        -> FAKEALIVE++；<3 只记账；>=3 杀该进程并重拉
#   3. 无 LISTEN 也无进程                   -> MISS，立刻重拉
#   4. 重拉：start -> 最多等 8 秒看 LISTEN -> 不通则重试，最多 3 次（间隔 2 秒）
#   5. 20 秒内已经拉过一次且仍不通          -> COOLDOWN，本轮不重复拉（防风暴）
#   6. 只 kill「本机这套 python 跑 server.py」的进程，别的一律不碰；-NoKill 可禁杀
#
# Pause: 建空文件 <Root>\reports\.watchdog\paused-server
# Dry run: -DryRun 只打日志不动手

param(
    [string]$Root = 'D:\WorkBuddy\2026-12-04-03-20-16',
    [int]$Port = 8770,
    [int]$FakeAliveLimit = 3,
    [int]$MaxRetries = 3,
    [int]$WaitListenSec = 20,   # 冷启动读大表可能 >8s；8 秒会在没起来前就判失败并重复拉起
    [int]$CooldownSec = 20,
    [int]$LoopSeconds = 50,
    [int]$ProbeEverySec = 10,
    [string]$Python = '',   # 留空时自动查找
    [switch]$NoKill,
    [switch]$DryRun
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

$wdDir     = Join-Path $Root 'reports\.watchdog'
$logPath   = Join-Path $wdDir 'server_keepalive.log'
$alertPath = Join-Path $wdDir 'alerts.log'
$statePath = Join-Path $wdDir 'server8770.json'
$pauseFlag = Join-Path $wdDir 'paused-server'
$workDir   = Join-Path $Root 'cave2'
$script    = 'server.py'

if (-not (Test-Path -LiteralPath $wdDir)) { New-Item -ItemType Directory -Force -Path $wdDir | Out-Null }

function L($m) {
    $line = '{0}  {1}' -f (Get-Date -Format 'MM-dd HH:mm:ss'), $m
    if (-not $DryRun) { $line | Out-File -LiteralPath $logPath -Append -Encoding utf8 }
    # Write-Host 不进管道：否则日志字符串会混进函数返回值，把「启动是否成功」的布尔判断污染成真
    Write-Host $line
}

function Alert($m) {
    # 告警：单独落一份 alerts.log（只追加、不删），并在主日志打 [ALERT]
    $line = '{0}  {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m
    if (-not $DryRun) { $line | Out-File -LiteralPath $alertPath -Append -Encoding utf8 }
    L ('[ALERT] ' + $m)
}

function Invoke-ReverseGuard {
    # #207：USB 重枚举会清空 adb reverse 表，设备上 127.0.0.1:8770 立刻被拒、客户端卡 loading。
    # 每轮先让 reverse_guard.py 保证 tcp:8770 在位（设备离线它自己只记一行、不重试）。
    # 本函数只调外部只读工具：不动 8770 进程、不碰 server.py；成功不写日志，避免每分钟刷屏。
    $guard = 'D:\Tools\orca-env\reverse_guard.py'
    if (-not (Test-Path -LiteralPath $guard)) { return }
    $exe = $Python
    $cand = Join-Path (Split-Path -Parent $Python) 'python.exe'
    if (Test-Path -LiteralPath $cand) { $exe = $cand }
    try {
        $out = & $exe $guard --once --quiet 2>&1
        if ($LASTEXITCODE -ne 0) { L ('REVERSE-GUARD exit={0} out={1}' -f $LASTEXITCODE, (($out | Select-Object -First 3) -join ' ')) }
    } catch {
        L ('REVERSE-GUARD failed: ' + $_.Exception.Message)
    }
}

function Test-Listen {
    try { return @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop).Count -gt 0 }
    catch { return $false }
}

function Get-ServerProcs([string]$py) {
    # 只认「本机这套 python 跑 server.py」的进程：ExecutablePath 必须等于 $py，命令行含 server.py。
    # 已知局限：同机若还有别的项目用同一解释器跑 server.py，会被认成假活（日志里带 pid 可核）。
    # 刻意用 foreach + 逐个 if：PS5.1 下管道里嵌套 -and 的写法实测会漏（proc 恒为 False）。
    $out = @()
    foreach ($proc in (Get-CimInstance Win32_Process -Filter "Name='python.exe' or Name='pythonw.exe'" -ErrorAction SilentlyContinue)) {
        if (-not $proc.CommandLine) { continue }
        if ($proc.CommandLine -notmatch 'server\.py') { continue }
        if (-not $proc.ExecutablePath) { continue }
        if ($proc.ExecutablePath -ne $py) { continue }
        $out += $proc
    }
    return ,$out
}

function FmtT($dt) {
    if ($dt -is [datetime]) { return $dt.ToString('s') }
    return $null
}

function Save-State($obj) {
    if ($DryRun) { return }
    $obj | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding utf8
}

function Start-AndWait($tag) {
    if (-not (Test-Path -LiteralPath $Python)) { L "ERROR python not found: $Python"; return $false }
    for ($i = 1; $i -le $MaxRetries; $i++) {
        if ($DryRun) { L ("DryRun: would start ($tag) try $i/$MaxRetries"); return $false }
        try {
            # 12-11 订正：原来这里只传 $script，不带 --port，拉起来的实例走默认端口，
            # 和手工起的 --port 8770 抢同一个端口变双实例（4412/10036 那次），日志行号失真。
            Start-Process -FilePath $Python -ArgumentList @($script, '--port', $Port) -WorkingDirectory $workDir -WindowStyle Hidden
            L ("STARTED ($tag) try $i/$MaxRetries : $Python $script --port $Port in $workDir")
        } catch {
            L ("ERROR start failed ($tag) try $i/$MaxRetries : " + $_.Exception.Message)
            Start-Sleep -Seconds 2
            continue
        }
        $t0 = Get-Date
        $deadline = $t0.AddSeconds($WaitListenSec)
        while ((Get-Date) -lt $deadline) {
            if (Test-Listen) {
                L ("RECOVERED ($tag) try $i/$MaxRetries after {0:N1}s" -f ((Get-Date) - $t0).TotalSeconds)
                return $true
            }
            Start-Sleep -Milliseconds 500
        }
        L ("START-NOTLISTEN ($tag) try $i/$MaxRetries within ${WaitListenSec}s")
        if ($i -lt $MaxRetries) { Start-Sleep -Seconds 2 }
    }
    L 'START-FAILED all retries exhausted'
    return $false
}

function Invoke-Probe {
    # 返回退出码：0 健康/已恢复，1 跳过（冷却/暂停/NoKill），2 起不来
    if (-not (Test-Path -LiteralPath $workDir)) { L "ERROR root missing: $workDir"; return 2 }

    $st = @{ misses = 0; fakeAlive = 0; lastStartAt = $null; lastOkAt = $null; alert = $false }
    if (Test-Path -LiteralPath $statePath) {
        try {
            $old = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
            if ($null -ne $old.misses)    { $st.misses = [int]$old.misses }
            if ($null -ne $old.fakeAlive) { $st.fakeAlive = [int]$old.fakeAlive }
            if ($old.lastStartAt) { $st.lastStartAt = [datetime]$old.lastStartAt }
            if ($old.lastOkAt)    { $st.lastOkAt = [datetime]$old.lastOkAt }
            if ($null -ne $old.alert) { $st.alert = [bool]$old.alert }
        } catch { }
    }

    $procs  = Get-ServerProcs $Python
    $listen = Test-Listen

    if ($listen) {
        L ("OK listening=True proc={0}" -f ($procs.Count -gt 0))
        if ($st.alert) { L '[ALERT-CLEARED] 端口已恢复，告警解除' }
        Save-State @{ misses = 0; fakeAlive = 0; alert = $false; lastOkAt = (Get-Date).ToString('s'); lastStartAt = (FmtT $st.lastStartAt) }
        return 0
    }

    $cooling = $false
    if ($st.lastStartAt -and ((Get-Date) - $st.lastStartAt).TotalSeconds -lt $CooldownSec) { $cooling = $true }

    # 12-10 订正（#64 第三次撞）：手工 restart_server.ps1 起的是 python.exe，keepalive 起的是 pythonw.exe，
    # 重启脚本「先杀后起」的空窗正好落进本轮探测 → 判 MISS 再起一个 → 两个实例抢 8770，
    # 后起的变假活，双实例同时写 server.log 会让行号证据全部失真。
    # 只要本机还有「别的解释器跑着 server.py」，就先当启动中不抢；连 3 轮（约 30 秒）还不起才按 MISS 处理。
    if (-not $listen -and $procs.Count -eq 0) {
        $anySrv = @()
        foreach ($p in (Get-CimInstance Win32_Process -Filter "Name='python.exe' or Name='pythonw.exe'" -ErrorAction SilentlyContinue)) {
            if ($p.CommandLine -and $p.CommandLine -match 'server\.py') { $anySrv += $p.ProcessId }
        }
        if ($anySrv.Count -gt 0) {
            if ($st.misses -lt 3) {
                $st.misses = $st.misses + 1
                L ("BOOTING {0}/3 other-interp server.py alive pid={1}, 本轮不抢起" -f $st.misses, ($anySrv -join ','))
                Save-State @{ misses = $st.misses; fakeAlive = 0; alert = $st.alert; lastOkAt = (FmtT $st.lastOkAt); lastStartAt = (FmtT $st.lastStartAt) }
                return 0
            }
            L ("BOOTING-STUCK pid={0} 已连 3 轮未见 LISTEN，改按 MISS 处理" -f ($anySrv -join ','))
        }
    }

    if ($procs.Count -gt 0) {
        $fa = $st.fakeAlive + 1
        $pids = ($procs | ForEach-Object { $_.ProcessId }) -join ','
        if ($fa -lt $FakeAliveLimit) {
            L ("FAKEALIVE {0}/{1} port {2} silent, proc alive pid={3}" -f $fa, $FakeAliveLimit, $Port, $pids)
            Save-State @{ misses = 0; fakeAlive = $fa; alert = $st.alert; lastOkAt = (FmtT $st.lastOkAt); lastStartAt = (FmtT $st.lastStartAt) }
            return 0
        }
        L ("FAKEALIVE {0}/{1} -> kill pid={2} and restart" -f $fa, $FakeAliveLimit, $pids)
        if ($cooling) { L 'COOLDOWN skip restart this round'; return 1 }
        if ($NoKill) { L 'NOKILL switch on: would kill, but skip'; return 1 }
        foreach ($p in $procs) {
            try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop; L ("KILLED pid={0}" -f $p.ProcessId) }
            catch { L ("KILL-FAILED pid={0}: {1}" -f $p.ProcessId, $_.Exception.Message) }
        }
        Start-Sleep -Milliseconds 500
        $ok = Start-AndWait 'fakealive'
        $okAt = (FmtT $st.lastOkAt)
        if ($ok) { $okAt = (Get-Date).ToString('s') }
        if (-not $ok -and -not $st.alert) { Alert ("端口 $Port 假活重启后 $MaxRetries 次重试仍不通") }
        if ($ok -and $st.alert) { L '[ALERT-CLEARED] 端口已恢复，告警解除' }
        Save-State @{ misses = 0; fakeAlive = 0; alert = (-not $ok); lastStartAt = (Get-Date).ToString('s'); lastOkAt = $okAt }
        if ($ok) { return 0 }
        return 2
    }

    $misses = $st.misses + 1
    L ("MISS {0} port {1} not listening, no server.py process" -f $misses, $Port)
    if ($cooling) {
        L 'COOLDOWN skip restart this round'
        Save-State @{ misses = $misses; fakeAlive = 0; alert = $st.alert; lastStartAt = (FmtT $st.lastStartAt); lastOkAt = (FmtT $st.lastOkAt) }
        return 1
    }
    $ok = Start-AndWait 'miss'
    $mLeft = $misses
    $okAt = (FmtT $st.lastOkAt)
    if ($ok) { $mLeft = 0; $okAt = (Get-Date).ToString('s') }
    if (-not $ok -and -not $st.alert) { Alert ("端口 $Port 消失，$MaxRetries 次重试仍起不来") }
    if ($ok -and $st.alert) { L '[ALERT-CLEARED] 端口已恢复，告警解除' }
    Save-State @{ misses = $mLeft; fakeAlive = 0; alert = (-not $ok); lastStartAt = (Get-Date).ToString('s'); lastOkAt = $okAt }
    if ($ok) { return 0 }
    return 2
}

# ------------------------------- 入口 -------------------------------
# #207：先补 reverse，再判 paused —— pause 只停「服务端看护」，不该让客户端连不回来
Invoke-ReverseGuard

if (Test-Path -LiteralPath $pauseFlag) { L 'PAUSED paused-server flag present, skip'; exit 0 }

if ($LoopSeconds -le 0 -or $LoopSeconds -le $ProbeEverySec) {
    exit (Invoke-Probe)
}

$loopEnd = (Get-Date).AddSeconds($LoopSeconds)
$lastCode = 0
while ((Get-Date) -lt $loopEnd) {
    $t0 = Get-Date
    $lastCode = Invoke-Probe
    if (Test-Path -LiteralPath $pauseFlag) { L 'PAUSED flag appeared, break loop'; break }
    $rest = $ProbeEverySec - ((Get-Date) - $t0).TotalSeconds
    if ($rest -gt 0) { Start-Sleep -Milliseconds ([int]($rest * 1000)) }
}
exit $lastCode
