<#
独立停摆看门狗 —— 不依赖任何 bot 或桥进程。

为什么要它
  监工（workBuddy）本身就是看门狗，但它挂在应用和桥上：应用被杀、桥没起来、或者
  监工自己这一轮崩了，它就报不出「大家都不干活」。2026-12-07 22:xx 到 12-08 03:xx
  五个多小时没人动，就是这个空档。
  这个脚本由 Windows 计划任务每 5 分钟跑一次，只读磁盘 + 读进程/端口，谁挂了都能发现：
    · 三个桌面应用（千问办公 / WorkBuddy / 豆包）是否还在
    · 三个 CDP 端口是否还应答
    · 项目目录最后一次落盘是多久以前

它做什么
  判定「停摆」= 静默超过阈值，且没有被 -Pause 标记挂起。
  然后按顺序：
    1) 尝试叫醒：orca agent send <session> "..." --now（不需要身份注入，桥死了也照发）
    2) 桌面弹窗 + 消息 + 追加到告警文件（不依赖任何聊天通道）
    3) 冷却期内不重复告警（默认 15 分钟）
  默认**不重启应用**（重启千问办公会掐断正在对话的那一轮）。要它自动重启加 -AutoRestart。

用法
  powershell -NoProfile -ExecutionPolicy Bypass -File watchdog.ps1 -DryRun
  powershell -NoProfile -ExecutionPolicy Bypass -File watchdog.ps1
  # 手动挂起（例如主人今天不看）：
  New-Item -ItemType File -Force "$Root\reports\.watchdog\paused"

退出码：0 正常/无告警；1 本轮发出了告警；2 参数或环境错误
#>
param(
    [string]$Root = 'D:\WorkBuddy\2026-12-04-03-20-16',
    [int]$SilenceMinutes = 20,
    [int]$BotIdleMinutes = 5,
    [int]$CooldownMinutes = 15,
    [string[]]$Sessions = @(
        '978fe66b-a1d3-4dcf-8469-b6c7e8fafc51',   # 豆包（手A，2026-12-08 重建后新会话）
        '72076743-6255-42be-b968-cb7a60c15ba7',   # 豆包2（手B，账号B）
        'a5283a59-9cf6-4fc5-ba5b-0f1fb2195072'    # workBuddy-监工
    ),
    [int[]]$Ports = @(9225, 9223, 9222),
    [switch]$AutoRestart,
    [switch]$DryRun
)

$ErrorActionPreference = 'Continue'
$wdDir = Join-Path $Root 'reports\.watchdog'
$logPath = Join-Path $wdDir 'watchdog.log'
$statePath = Join-Path $wdDir 'state.json'
$alertPath = Join-Path $Root 'reports\告警-停摆.md'
$pauseFlag = Join-Path $wdDir 'paused'

if (-not (Test-Path -LiteralPath $wdDir)) { New-Item -ItemType Directory -Force -Path $wdDir | Out-Null }

function L($m) {
    $line = '{0}  {1}' -f (Get-Date -Format 'MM-dd HH:mm:ss'), $m
    if (-not $DryRun) {
        $line | Out-File -LiteralPath $logPath -Append -Encoding utf8
    }
    Write-Host $line
}

# orca CLI 的 stdout 前面会混进 crashpad 噪声行（例如
# "[1210/192529.988:ERROR:...registration_protocol_win.cc:136] ..."），
# 直接 ConvertFrom-Json 会整轮解析失败，导致「按 bot 判」整段被 catch 吞掉。
# 这里先把 JSON 块从首尾噪声里切出来再解析（12-10 修）。
function Get-OrcaAgents($exe) {
    # 12-10 二次修：上一版在交互式 PS 里全绿，但计划任务（wscript -> powershell.exe 5.1）
    # 从 19:27 起连续 7 轮全红「传入的对象无效」。PS 5.1 的 ConvertFrom-Json 对 orca 输出
    # 不认前缀噪声、也认不准字符串里的 `//`，继续调它性价比太低。
    # 解析改由 python 垫片做（agent_state.py），PS 只读它落下的规范 JSON。
    $py  = 'C:\Users\fz\AppData\Local\Programs\Python\Python312\python.exe'
    $gen = 'D:\Tools\orca-env\agent_state.py'
    $out = 'D:\Tools\orca-env\agent_state.json'
    if ((Test-Path -LiteralPath $py) -and (Test-Path -LiteralPath $gen)) {
        & $py $gen 2>$null | Out-Null
        if (Test-Path -LiteralPath $out) {
            try { return @((Get-Content -LiteralPath $out -Raw -Encoding UTF8 | ConvertFrom-Json)) } catch { }
        }
    }
    # 兜底：直接调 CLI，尽力剥掉前缀噪声（可能失败，失败就返回空）
    $raw = (& $exe agent list --json 2>$null | Out-String)
    if (-not $raw) { return @() }
    $i = $raw.IndexOf('{')
    if ($i -lt 0) { return @() }
    $json = $raw.Substring($i)
    $last = $json.LastIndexOf('}')
    if ($last -ge 0) { $json = $json.Substring(0, $last + 1) }
    try { return @((($json | ConvertFrom-Json).result.agents)) } catch { return @() }
}

if (-not (Test-Path -LiteralPath $Root)) { L ("ERROR 项目根不存在: $Root"); exit 2 }

# ---------- 挂起标记 ----------
if (Test-Path -LiteralPath $pauseFlag) {
    L ('PAUSED 存在挂起标记 ' + $pauseFlag + '，本轮不判定')
    exit 0
}

# ---------- 机器人清单（含「已暂停」） ----------
# Orca 里暂停了的机器人：不叫醒、不算它停摆、也不因为它的应用没开而告警（2026-12-11）。
# 以前它照样被叫，一叫桥就把它的应用启动起来 —— 主人明明已经把它停了。
$orca = Join-Path $env:LOCALAPPDATA 'Programs\orca\resources\bin\orca.exe'
if (-not (Test-Path -LiteralPath $orca)) { $orca = (Get-Command orca.exe -ErrorAction SilentlyContinue).Source }
$all = @()
if ($orca) { try { $all = @(Get-OrcaAgents $orca) } catch { $all = @() } }
$pausedBots = @($all | Where-Object { $_.paused })

# ---------- 最后一次落盘 ----------
$patterns = @(
    (Join-Path $Root 'cave2\server.log'),
    (Join-Path $Root 'cave2\stdout.*.log'),
    (Join-Path $Root 'cave2\state\*.json'),
    (Join-Path $Root 'reports\*.md'),
    (Join-Path $Root 'reports\inbox\*\*.md')
)
$last = $null
foreach ($pat in $patterns) {
    Get-ChildItem -Path $pat -File -ErrorAction SilentlyContinue | ForEach-Object {
        if (-not $last -or $_.LastWriteTime -gt $last) { $last = $_.LastWriteTime }
    }
}
if (-not $last) { L 'ERROR 找不到任何落盘文件（路径配错了？）'; exit 2 }

$silent = [math]::Round(((Get-Date) - $last).TotalMinutes, 1)

# ---------- 应用与端口 ----------
$apps = [ordered]@{
    '千问办公' = 'QwenWorkCN'
    'WorkBuddy' = 'WorkBuddy-app'
    '豆包' = 'Doubao'
}
$appAgents = @{ '千问办公' = @('qwenwork'); 'WorkBuddy' = @('workbuddy'); '豆包' = @('doubao', 'doubao4') }
$appPaused = @{}
$appState = foreach ($k in $apps.Keys) {
    # 这个应用对应的机器人全都暂停了：它的应用没开是正常的，记成 paused，后面不告警
    $known = @($all | Where-Object { $appAgents[$k] -contains $_.agent })
    if ($known.Count -gt 0 -and @($known | Where-Object { -not $_.paused }).Count -eq 0) {
        $appPaused[$k] = $true
        '{0}=paused' -f $k
        continue
    }
    $n = ((Get-Process -Name $apps[$k] -ErrorAction SilentlyContinue) | Measure-Object).Count
    '{0}={1}' -f $k, $(if ($n -gt 0) { "up($n)" } else { 'DOWN' })
}
$portState = foreach ($p in $Ports) {
    $ok = $false
    try { $null = Invoke-RestMethod ("http://127.0.0.1:{0}/json/version" -f $p) -TimeoutSec 3; $ok = $true } catch { }
    '{0}={1}' -f $p, $(if ($ok) { 'ok' } else { 'no' })
}

$pausedNames = @($pausedBots | Group-Object agent | ForEach-Object {
    $n = @($_.Group | Where-Object { $_.title -ne 'Home' } | Select-Object -First 1)
    if ($n.Count -gt 0) { $n[0].title } else { $_.Name + '(Home)' }
})
L ('silent={0}min apps[{1}] ports[{2}] paused[{3}]' -f $silent, ($appState -join ' '), ($portState -join ' '), ($pausedNames -join ','))

# ---------- 垫片热替换（编译时被占用 → 落 .pending，这里等它空下来自动换） ----------
$npmDir = Join-Path $env:APPDATA 'npm'
foreach ($pend in (Get-ChildItem -Path $npmDir -Filter '*.exe.pending' -File -ErrorAction SilentlyContinue)) {
    $target = $pend.FullName -replace '\.pending$', ''
    $leaf = Split-Path $target -Leaf
    $busy = @(Get-CimInstance Win32_Process -Filter ("Name='$leaf'") -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -eq $target })
    if ($busy.Count -eq 0) {
        try {
            Move-Item -LiteralPath $pend.FullName -Destination $target -Force -ErrorAction Stop
            L ('shim swaps in: ' + $leaf)
        } catch { }
    }
}

# 12-08：Orca 没开、或一个桥进程都没有时，不判停摆。
# 这条告警本来是「机器人不动了」，主人已经把 Orca 退掉的时候它只是噪声。
$orcaProc = Get-Process -Name Orca -ErrorAction SilentlyContinue
$bridgeAlive = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'qw_acp|wb_acp|doubao_acp' }).Count
# 12-12 改：只有 Orca 真没开才整轮跳过。桥进程为 0 不再跳过（旧行为让「卡住」这件事没人盯，
# 13:22 / 13:27 连着两轮打 SKIP）。后面按 bot 判用的是 orca agent list 的 state / updatedAt，
# 叫醒用 orca agent send（本来就不需要桥），桥挂了照样能判、能叫。
if (-not $orcaProc) {
    L 'SKIP Orca 未运行（进程 0 个），本轮不判停摆'
    exit 0
}
if ($bridgeAlive -eq 0) {
    L '桥进程 0 个：改按 orca agent list 的 state 判停摆（不再整轮跳过）'
}

# ---------- 按 bot 分别判（12-10）：整体还在落盘时，也可能有一支援着单却停了 ----------
# 做法：队列里没关的单按「负责」归到各 bot；该 bot 在 Orca 里所有会话都不是 working、
# 且最近一次活动已超过 $BotIdleMinutes（默认 5 分钟，与整体静默阈值 $SilenceMinutes 分开），就单独叫它（各自冷却 $CooldownMinutes）。
# 大脑（doubao）只在「队列有待领单、且三支执行 bot 都没在 working」时才叫——那是派活失灵。
$perbotLog = @()
$pbSave = $false
$queueFile = Join-Path $Root 'reports\待派队列.md'
$openRows = @()
if (Test-Path -LiteralPath $queueFile) {
    # 12-12：队列里混着三种表——5 列（单号|状态|任务|指派|备注）、4 列（单号|状态+任务|指派|备注）、
    # 3 列（项|状态|内容，**根本没有指派列**）。原来按固定下标取 owner：3 列表取到的是「内容」，
    # 「待领」单归不到任何人；5/4 列表也曾把备注当 owner。改成按**表头里「指派/负责」那一列的位置**取。
    $ownerIdx = -1
    $rowsAcc = New-Object System.Collections.ArrayList
    # 12-12 补：$lastRows 只装「最后一张表」的行，用来判「已派单是否真落地」——
    # 全量 $rowsAcc 里堆着上百条历史已派单，按它判会天天误报。
    $lastRows = New-Object System.Collections.ArrayList
    foreach ($line in (Get-Content -LiteralPath $queueFile -Encoding UTF8)) {
        if ($line -notmatch '^\s*\|') { $ownerIdx = -1; continue }
        $c = @($line.Trim().Trim('|').Split('|') | ForEach-Object { $_.Trim() })
        if ($c.Count -eq 0) { continue }
        if (((($c -join '') -replace '[-: ]', '')) -eq '') { continue }
        if ($c[0] -match '^(#|项|单号|编号)$') {
            $ownerIdx = -1
            for ($i = 0; $i -lt $c.Count; $i++) { if ($c[$i] -match '^(指派|负责|负责人|owner)$') { $ownerIdx = $i } }
            $lastRows = New-Object System.Collections.ArrayList
            continue
        }
        if ($c[0] -notmatch '^\d+$') { continue }
        $own = ''
        if ($ownerIdx -ge 0 -and $ownerIdx -lt $c.Count) { $own = $c[$ownerIdx] }
        [void]$rowsAcc.Add([pscustomobject]@{ num = $c[0]; status = $c[1]; owner = $own })
        [void]$lastRows.Add([pscustomobject]@{ num = $c[0]; status = $c[1]; owner = $own })
    }
    # 终态集合 12-12 扩到 关闭/跳过/作废/已派/撤单/结案/挂起：旧代码只认 完成|留档，
    # 于是关掉的单还挂着 owner 被反复叫（#91/#94/#96 被点过名）。
    $openRows = @($rowsAcc | Where-Object {
        $_.status -notmatch '^(完成|留档|关闭|跳过|作废|已派|撤单|不做了|结案|挂起)' -and $_.status -notmatch '作废'
    })
}
$orca = Join-Path $env:LOCALAPPDATA 'Programs\orca\resources\bin\orca.exe'
if (-not (Test-Path -LiteralPath $orca)) { $orca = (Get-Command orca.exe -ErrorAction SilentlyContinue).Source }
if ($orca) {
    try {
        # 已暂停的机器人整组跳过：不判它闲着，也不叫它
        $all = @($all | Where-Object { -not $_.paused })
        $pbPath = Join-Path $wdDir 'perbot-state.json'
        $pb = @{}
        if (Test-Path -LiteralPath $pbPath) {
            try { (Get-Content -LiteralPath $pbPath -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $pb[$_.Name] = $_.Value } } catch { }
        }
        $nowMs = [int64]([DateTime]::UtcNow - (Get-Date '1970-01-01')).TotalMilliseconds
        # 12-11 12:1x：原来按 agent 名分组，而 Orca 里「豆包test」的 agent 名也叫 doubao，被并进大脑那组，
        # 而大脑只认「待领」单，于是豆包test 名下「已派」的单永远不会被叫（11:56 派 #77 后它 3 分钟就交了，没人知道）。
        # 同时 doubao4 的 owner 模式只写「分身」，豆包分身2 的单也算进豆包分身那组。
        # 改成按会话标题分组，owner 模式写死到标题，避免再串组。
        $anyWorkerBusy = @($all | Where-Object { $_.title -ne '豆包' -and $_.state -eq 'working' }).Count -gt 0
        foreach ($grp in ($all | Group-Object title)) {
            if (@($grp.Group).Count -eq 0) { continue }
            $key = $grp.Name
            $isBrain = ($key -eq '豆包')
            if ($isBrain) { $mine = @($openRows | Where-Object { $_.status -like '待领*' }) }
            else {
                $ownerPat = switch -Regex ($key) {
                    '^豆包test$'  { '^豆包test$' }
                    '^豆包分身2$' { '^豆包分身2$' }
                    '^豆包分身$'  { '^豆包分身$' }
                    '^workBuddy$' { '监工|workBuddy' }
                    '^千问$'      { '千问' }
                    default { '' }
                }
                if (-not $ownerPat) { continue }
                $mine = @($openRows | Where-Object { $_.owner -imatch $ownerPat })
            }
            if ($mine.Count -eq 0) { continue }
            $isWorking = @($grp.Group | Where-Object { $_.state -eq 'working' }).Count -gt 0
            $lastMs = [int64](($grp.Group | Measure-Object updatedAt -Maximum).Maximum)
            $idleMin = [math]::Round(($nowMs - $lastMs) / 60000, 1)
            $nums = ($mine | ForEach-Object { $_.num }) -join ','
            $perbotLog += ('{0}={1}' -f $key, $(if ($isWorking) { 'working' } else { 'idle ' + $idleMin + 'm open#' + $nums }))
            if ($isWorking -or $idleMin -lt $BotIdleMinutes) { continue }
            if ($isBrain -and $anyWorkerBusy) { $perbotLog[-1] += ' 有bot在做,不叫'; continue }
            $la = $null
            if ($pb[$key]) { try { $la = [datetime]$pb[$key] } catch { } }
            if ($la -and ((Get-Date) - $la).TotalMinutes -lt $CooldownMinutes) { $perbotLog[-1] += ' cooldown'; continue }
            $live = @($grp.Group | Where-Object { $_.orcaSessionId -notlike 'bot-group-member-*' -and $_.title -ne 'Home' } | Sort-Object updatedAt -Descending)
            if ($live.Count -eq 0) { $perbotLog[-1] += ' no-session'; continue }
            if ($isBrain) { $w = ('看门狗：队列有待领单（#{0}），三支执行 bot 都闲着，但 {1} 分钟没人动。请立刻跑 D:\Tools\orca-env\queue_dispatch.py 派单；派不出去就看 dispatch.log。' -f $nums, [int]$idleMin) }
            else { $w = ('看门狗：你名下的工单 #{0} 还没收工，但你已 {1} 分钟没有动静。还在做就继续做完并落盘；卡住了就投 handoff 说明卡在哪一步。' -f $nums, [int]$idleMin) }
            if ($DryRun) { $perbotLog[-1] += ' DRY'; continue }
            $r = & $orca agent send $live[0].orcaSessionId $w --now --json 2>&1
            $ok = ($r | Out-String) -match '"ok"\s*:\s*true'
            L ('  PERBOT ALERT {0} idle {1}min open#{2} -> wake {3} {4}' -f $key, $idleMin, $nums, $live[0].orcaSessionId.Substring(0, 8), $(if ($ok) { 'ok' } else { 'failed' }))
            ('## 单 bot 停警 {0}：{1} 名下 #{2} 未收工，已 {3} 分钟无动静' -f (Get-Date -Format 'yyyy-MM-dd HH:mm'), $key, $nums, $idleMin) | Out-File -LiteralPath $alertPath -Append -Encoding utf8
            $pb[$key] = (Get-Date).ToString('s')
            $pbSave = $true
        }
        # ---------- 12-12 补：已派单闭环看护 ----------
        # 队列里「已派」被当终态，dispatch 一旦标了状态但消息没真到 bot，那张单此后无人盯，
        # 就是「一直停着没人知道」。判据：队列最后一张表里有已派单 + 三支执行 bot 都非 working
        # + dispatch.log 超 15 分钟没动 → 叫大脑一次核派单（冷却 30 分钟，用 pb 里的「派单闭环」键）。
        $dispRows = @()
        if ($lastRows) { $dispRows = @($lastRows | Where-Object { $_ -and $_.status -like '已派*' }) }
        if ($dispRows.Count -gt 0) {
            $dl = 'D:\Tools\orca-env\dispatch.log'
            $dAge = 999
            if (Test-Path -LiteralPath $dl) { $dAge = [math]::Round(((Get-Date) - (Get-Item -LiteralPath $dl).LastWriteTime).TotalMinutes, 1) }
            $dNums = ($dispRows | ForEach-Object { $_.num }) -join ','
            $busyW = @($all | Where-Object { $_.title -ne '豆包' -and $_.state -eq 'working' }).Count
            $key2 = '派单闭环'
            $la2 = $null
            if ($pb[$key2]) { try { $la2 = [datetime]$pb[$key2] } catch { } }
            $cool2 = (-not $la2) -or (((Get-Date) - $la2).TotalMinutes -ge 30)
            $need2 = ($busyW -eq 0 -and $dAge -gt 15 -and $cool2)
            $perbotLog += ('派单闭环 已派#{0} log{1}m 在场{2} -> {3}' -f $dNums, $dAge, $busyW, $(if ($need2) { '叫大脑' } else { '不叫' }))
            if ($need2 -and -not $DryRun) {
                $brain = @($all | Where-Object { $_.title -eq '豆包' -and $_.orcaSessionId -notlike 'bot-group-member-*' } | Sort-Object updatedAt -Descending)
                if ($brain.Count -gt 0) {
                    $w2 = ('看门狗：队列里有已派单 #{0}，但三支执行 bot 都没在动，dispatch.log 已 {1} 分钟没更新——派单可能没落地。请核对 dispatch.log 和各 bot 回执，必要时用 orca agent send 直派。' -f $dNums, [int]$dAge)
                    $r2 = & $orca agent send $brain[0].orcaSessionId $w2 --now --json 2>&1
                    $ok2 = ($r2 | Out-String) -match '"ok"\s*:\s*true'
                    L ('  DISPATCH ALERT 已派#{0} 无人动 log{1}m -> wake {2} {3}' -f $dNums, $dAge, $brain[0].orcaSessionId.Substring(0, 8), $(if ($ok2) { 'ok' } else { 'failed' }))
                    $pb[$key2] = (Get-Date).ToString('s')
                    $pbSave = $true
                }
            }
        }
        if ($pbSave) { $pb | ConvertTo-Json | Set-Content -LiteralPath $pbPath -Encoding utf8 }
    } catch { L ('  按 bot 判失败：' + $_.Exception.Message) }
}
if ($perbotLog.Count -gt 0) { L ('perbot ' + ($perbotLog -join '　')) }

# 12-11：队列里没有未完成的工单时，项目安静是正常的，不告警、不叫人。
# 以前只看「多久没落盘」：活全干完后项目不再落盘，每 25 分钟就叫醒一次 workBuddy 和豆包分身，
# 它们回一句「没有卡住」又被算成一次落盘，然后循环下去（12-11 上午叫了 14 次）。
# 队列文件找不到时不走这条，照旧按落盘判。
if (Test-Path -LiteralPath $queueFile) {
    if ($openRows.Count -eq 0) {
        L ('QUIET 队列里没有未完成的工单，静默 {0} 分钟是正常的，本轮不告警' -f $silent)
        exit 0
    }
}

if ($silent -lt $SilenceMinutes) {
    L 'OK 还在动，不用管'
    # 记录一次「动过」的时间，供人工核对
    if (-not $DryRun) {
        @{ lastSeen = $last.ToString('s'); silent = $silent; at = (Get-Date).ToString('s') } |
            ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding utf8
    }
    exit 0
}

# ---------- 冷却 ----------
$lastAlert = $null
if (Test-Path -LiteralPath $statePath) {
    try {
        $st = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
        if ($st.lastAlertAt) { $lastAlert = [datetime]$st.lastAlertAt }
    } catch { }
}
if ($lastAlert -and ((Get-Date) - $lastAlert).TotalMinutes -lt $CooldownMinutes) {
    L ('COOLDOWN 上次告警 {0:HH:mm} 还在冷却期，本轮只记日志' -f $lastAlert)
    exit 0
}

# ---------- 判定停摆 ----------
$deadApps = @($apps.Keys | Where-Object { -not $appPaused[$_] -and ((Get-Process -Name $apps[$_] -ErrorAction SilentlyContinue) | Measure-Object).Count -eq 0 })
$reason = if ($deadApps.Count -gt 0) { '应用已退出：' + ($deadApps -join '、') } else { '应用都在，但没有任何落盘' }

L ('ALERT 停摆 {0} 分钟（最后落盘 {1:HH:mm}）；{2}' -f $silent, $last, $reason)

if ($DryRun) { L 'DryRun：不叫醒、不弹窗、不落告警文件'; exit 1 }

# ---------- 1) 叫醒 bot（不需要身份，桥挂了也能发） ----------
$orca = Join-Path $env:LOCALAPPDATA 'Programs\orca\resources\bin\orca.exe'
if (-not (Test-Path -LiteralPath $orca)) { $orca = (Get-Command orca.exe -ErrorAction SilentlyContinue).Source }
$wakeText = ('看门狗：项目 {0} 分钟没有新落盘（最后 {1:HH:mm}）。若你这一轮已经结束，请立刻说明卡在哪；若还有活，继续做完并落卡。' -f [int]$silent, $last)
if ($orca) {
    # 12-10 订正：写死的 $Sessions 是 12-08 的旧会话，叫了也到不了现在的 bot（日志却记 ok）。
    # 改为每次现查：每个 bot 取最近活跃的普通会话（排除 bot-group-member-* 与标题 Home）。
    $targets = @()
    try {
        $agents = @($all)
        $targets = @($agents | Where-Object { $_.orcaSessionId -notlike 'bot-group-member-*' -and $_.title -ne 'Home' } |
            Sort-Object updatedAt -Descending | Group-Object agent | ForEach-Object { $_.Group[0] })
    } catch { L ('  会话现查失败，退回写死名单：' + $_.Exception.Message) }
    if ($targets.Count -eq 0) { $targets = @($Sessions | ForEach-Object { [pscustomobject]@{ agent = ''; orcaSessionId = $_ } }) }
    # 队列里没有「待领」时叫大脑没有意义（它只会白耗积分），只在有待领单时才叫它
    $queueHasTodo = $false
    $queueFile = Join-Path $Root 'reports\待派队列.md'
    if (Test-Path -LiteralPath $queueFile) { $queueHasTodo = [bool](Select-String -LiteralPath $queueFile -Pattern '\|\s*待领' -Quiet) }
    foreach ($t in $targets) {
        $sid = $t.orcaSessionId
        $isBrain = ($t.agent -eq 'doubao')
        if ($isBrain -and -not $queueHasTodo) { L ('  skip 大脑 ' + $sid.Substring(0, 8) + '：队列无待领，不叫'); continue }
        $msg = $wakeText
        if ($isBrain) { $msg = ('看门狗：队列有待领单，但项目 {0} 分钟没有新落盘（最后 {1:HH:mm}）。请立刻跑 D:\Tools\orca-env\queue_dispatch.py 派单；派不出去就看 dispatch.log。' -f [int]$silent, $last) }
        $r = & $orca agent send $sid $msg --now --json 2>&1
        $ok = ($r | Out-String) -match '"ok"\s*:\s*true'
        L ('  wake {0} -> {1}' -f $sid.Substring(0, 8), $(if ($ok) { 'ok' } else { 'failed: ' + (($r | Out-String).Trim() -replace "`r?`n", ' ').Substring(0, [Math]::Min(90, (($r | Out-String).Trim()).Length)) }))
    }
} else {
    L '  wake 跳过：找不到 orca.exe'
}

# ---------- 2) 可选：重启挂掉的应用 ----------
if ($AutoRestart -and $deadApps.Count -gt 0) {
    foreach ($a in $deadApps) {
        L ('  restart ' + $a + '（-AutoRestart 已开）')
        switch ($a) {
            '千问办公' { Start-Process (Join-Path $env:ProgramFiles 'QwenWorkCN\Launcher.exe') -ArgumentList '--remote-debugging-port=9225','--remote-allow-origins=*' }
            'WorkBuddy' { $p = 'D:\App\WorkBuddy\WorkBuddy.exe'; if (Test-Path $p) { Start-Process $p } }
            '豆包' { $bat = 'D:\Tools\doubao-agent\start_doubao_cdp.bat'; if (Test-Path $bat) { Start-Process $bat } }
        }
        Start-Sleep -Seconds 3
    }
}

# ---------- 3) 告警（不依赖任何聊天通道） ----------
$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm'
$body = @"
## 停摆告警 $stamp

- 静默 **$silent 分钟**（最后落盘 $($last.ToString('yyyy-MM-dd HH:mm:ss')))
- 判定：$reason
- 应用：$($appState -join '　')
- 端口：$($portState -join '　')
- 已尝试叫醒：$($targets.Count) 个会话（现查，见 watchdog.log）
- 自动重启：$(if ($AutoRestart) { '已开' } else { '未开（需手动）' })

处理建议：先看 ``reports\.watchdog\watchdog.log``，再决定是重启对应应用，还是让 bot 继续。

"@
$body | Out-File -LiteralPath $alertPath -Append -Encoding utf8

try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $ni = New-Object System.Windows.Forms.NotifyIcon
    $ni.Icon = [System.Drawing.SystemIcons]::Warning
    $ni.Visible = $true
    $ni.ShowBalloonTip(20000, '项目停摆告警', ("$silent 分钟无落盘：$reason"), [System.Windows.Forms.ToolTipIcon]::Warning)
    Start-Sleep -Seconds 6
    $ni.Dispose()
} catch { L ('  balloon 失败: ' + $_.Exception.Message) }

try { & msg.exe $env:USERNAME ("[cave2] 停摆 $silent 分钟：$reason") 2>&1 | Out-Null } catch { }

# ---------- 4) 冷却状态 ----------
@{ lastAlertAt = (Get-Date).ToString('s'); silent = $silent; lastSeen = $last.ToString('s'); reason = $reason } |
    ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding utf8

L 'ALERT 已发出'
exit 1