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
    1) 尝试叫醒：orca agent send <session> "..."（不带 --now：正常排队，不打断对方正在跑的长任务；空闲的 bot 也会立刻收到）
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
    [switch]$DryRun,
    # #208 自测开关：只打印「直呼执行位」判定表，不发消息、不落盘
    [switch]$SelfTestDirect,
    # 12-13 #202：仅测试用注入点，默认空 = 走真实探测，不影响生产语义
    [string]$AdbDevicesOverride = '',
    [string]$QueueFileOverride = '',
    # 12-13 #209：仅测试用注入点，-1 = 走真实产出时间；>=0 时直接当 $prodAge 用
    [double]$ProdAgeOverride = -1,
    # 12-13 #217：仅测试用注入点，空 = 走真实 D:\Tools\orca-env\dispatch.log；给路径时用它算 dAge
    [string]$DispatchLogOverride = ''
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

# #208：派单闭环告警「直呼执行位」的判定（纯函数，不 wake、不落盘，便于自测）
# 输入：已派行（含 num/owner）、在场 agent 列表（已排除 paused）、paused 标题、去重状态表、当前时间
# 输出：plan 数组，每项 { num, title, sid, why, key }，why=wake 才真发
function Get-DirectWakePlan {
    param($Rows, $Agents, [string[]]$PausedTitles = @(), $State = @{}, [datetime]$Now = (Get-Date))
    $pat = @{
        '豆包test'  = '^豆包test$'
        '豆包分身2' = '^豆包分身2$'
        '豆包分身'  = '^豆包分身$'
        'workBuddy' = '监工|workBuddy'
        '千问'      = '千问'
    }
    $plan = @()
    foreach ($r in @($Rows)) {
        $own = [string]$r.owner
        # #208：队列末几表是 3 列（项|状态|内容）、没有「负责」列，owner 取不到；
        # 用「整格恰好等于某个 bot 名」兜底定位（只认短格，不扫长散文，避免误命中）。
        if ((-not $own) -and $r.cells) {
            foreach ($cell in $r.cells) {
                if ($cell -match '^(豆包分身2|豆包分身|豆包test|千问|workBuddy|监工)$') { $own = $cell; break }
            }
        }
        if (-not $own) { continue }
        foreach ($t in $pat.Keys) {
            if ($own -notmatch $pat[$t]) { continue }
            # paused 的千问 / workBuddy（以及任何 paused bot）永不 wake
            if ($PausedTitles -contains $t) { $plan += [pscustomobject]@{ num = $r.num; title = $t; sid = ''; why = 'paused'; key = '' }; continue }
            $grp = @($Agents | Where-Object { $_.title -eq $t })
            if ($grp.Count -eq 0) { $plan += [pscustomobject]@{ num = $r.num; title = $t; sid = ''; why = 'no-agent'; key = '' }; continue }
            # 12-22：对方正在 working 就别再叫（避免把催促排到它当前任务后面、造成连发/重复）
            if (@($grp | Where-Object { $_.state -eq 'working' }).Count -gt 0) { $plan += [pscustomobject]@{ num = $r.num; title = $t; sid = ''; why = 'working'; key = '' }; continue }
            $live = @($grp | Where-Object { $_.orcaSessionId -notlike 'bot-group-member-*' } | Sort-Object updatedAt -Descending)
            if ($live.Count -eq 0) { $plan += [pscustomobject]@{ num = $r.num; title = $t; sid = ''; why = 'no-session'; key = '' }; continue }
            $key = '直呼#' + $r.num + '@' + $t
            $la = $null
            if ($State[$key]) { try { $la = [datetime]$State[$key] } catch { } }
            if ($la -and ($Now - $la).TotalMinutes -lt 10) { $plan += [pscustomobject]@{ num = $r.num; title = $t; sid = $live[0].orcaSessionId; why = 'cooldown'; key = $key }; continue }
            $plan += [pscustomobject]@{ num = $r.num; title = $t; sid = $live[0].orcaSessionId; why = 'wake'; key = $key }
        }
    }
    return $plan
}

# #208 自测：喂固定夹具，打印判定表，不发消息、不落盘（-SelfTestDirect 时才跑）
if ($SelfTestDirect) {
    $fitAgents = @(
        [pscustomobject]@{ title = '豆包'; orcaSessionId = 'fbc5cf9a-0000-0000-0000-000000000000'; state = 'idle'; updatedAt = 0 }
        [pscustomobject]@{ title = '豆包分身2'; orcaSessionId = 'c5c220cd-0000-0000-0000-000000000000'; state = 'idle'; updatedAt = 0 }
        [pscustomobject]@{ title = '豆包分身'; orcaSessionId = 'd0f76820-0000-0000-0000-000000000000'; state = 'idle'; updatedAt = 0 }
        [pscustomobject]@{ title = '千问'; orcaSessionId = 'qwen-0000-0000-0000-000000000000'; state = 'idle'; updatedAt = 0 }
        [pscustomobject]@{ title = 'workBuddy'; orcaSessionId = 'wb-0000-0000-0000-000000000000'; state = 'idle'; updatedAt = 0 }
    )
    $fitRows = @(
        [pscustomobject]@{ num = '206'; status = '已派'; owner = '豆包分身2' }
        [pscustomobject]@{ num = '208'; status = '已派'; owner = '豆包分身' }
        [pscustomobject]@{ num = '209'; status = '已派'; owner = '千问' }
        [pscustomobject]@{ num = '210'; status = '已派'; owner = 'workBuddy' }
    )
    $p1 = Get-DirectWakePlan -Rows $fitRows -Agents $fitAgents -PausedTitles @() -State @{} -Now (Get-Date)
    L ('SELFTEST-DIRECT 无暂停 -> ' + (($p1 | ForEach-Object { '#{0}:{1}:{2}' -f $_.num, $_.title, $_.why }) -join ' '))
    $st = @{ '直呼#206@豆包分身2' = (Get-Date).AddMinutes(-5).ToString('s') }
    $p2 = Get-DirectWakePlan -Rows $fitRows -Agents $fitAgents -PausedTitles @('千问', 'workBuddy') -State $st -Now (Get-Date)
    L ('SELFTEST-DIRECT 暂停千问/workBuddy+206刚叫过5分钟 -> ' + (($p2 | ForEach-Object { '#{0}:{1}:{2}' -f $_.num, $_.title, $_.why }) -join ' '))
    exit 0
}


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
# 12-13 #204：排除看门狗自己写的告警文件，否则 ALERT 一落盘就把下一轮 silent 清零
# （02:57 那次：01:57 告警 → 02:02 报 silent=4.9min），等于报警后自我掩盖，真停摆会被跳过一轮。
# 只按文件全名排除，reports 目录整体口径不动；业务报告照旧算落盘。
$selfLanding = @($alertPath)
# 12-13 #209：产出窗口（prodAge）排除「非产出型落盘」——worklog 心跳日志、交接卡、心跳卡。
# 这些是过程记录，不算真机/服务端产出；不排就会让 prodAge 永不涨、「无产出」分支永不触发。
# 只用于 prodAge；silent（停摆判据）仍按 #204 口径只排 lookafter 自写告警文件，两套名单不共用。
$nonProductLanding = @('worklog-*.md', '卡-*.md', '心跳-*', '停-*.md', '旧-停-*.md', '待派队列.md')
# 12-13 #210 追加：`待派队列.md` 是大脑每轮重写的调度账本，不算执行位产出——
# 不排的话大脑改一次队列就把 prodAge 清零，正好掩盖「在场但没干活」。仅用于 prodAge，silent 口径不动。
# 12-13 #210：阻塞等待标记。bot 明确在等外部输入（人手指对照、等主人拍板等）时落
# reports\停-<bot>-<事项>.md（三行：等什么 / 谁在等 / 起始时间）。扫到且未过 TTL 就只留痕不叫，
# 免得「等外部输入」被当成停摆每 25 分钟刷一次。硬上限 30 分钟，超时自动失效照常告警；
# 同一时刻只允许 1 个，>=2 个视为集体停摆照常告警（防合法停摆被永久掩盖，#204 同类教训）。
# 12-13 #215：标记可自带 TTL——首行写 `TTL=<分钟>`（如 `TTL=240m`，m 可省）覆盖本人的 30m 缺省，
# 夹到上限 480 分钟防「写个 99999 变永久静默」；首行没写就沿用 30；写了但格式错按 30 并留一行日志。
# 只对「恰好 1 个标记」生效；>=2 个一律走集体停摆，任何人写的 TTL 行都不作数。
$blockTtlMinutes = 30
$blockMarkers = @()
try {
    $blockMarkers = @(Get-ChildItem -Path (Join-Path $Root 'reports\停-*.md') -File -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending)
} catch { }
$blockActive = $false
$blockNote = ''
if ($blockMarkers.Count -eq 1) {
    $bm = $blockMarkers[0]
    # 12-13 #215：读标记首行的 TTL=<分钟>，覆盖本人的缺省 TTL（只对本标记生效）。
    $bmTtl = $blockTtlMinutes
    $bmTtlBad = $false
    try {
        $bmFirst = Get-Content -LiteralPath $bm.FullName -TotalCount 1 -ErrorAction Stop
        if ($bmFirst -and $bmFirst -match 'TTL\s*=') {
            if ($bmFirst -match '^\s*TTL\s*=\s*(\d+(?:\.\d+)?)\s*m?\s*$') {
                $bmTtl = [int][math]::Round([double]$matches[1])
                if ($bmTtl -gt 480) {
                    L ('  标记 TTL 超过上限，夹到 480m：' + $bm.Name)
                    $bmTtl = 480
                } elseif ($bmTtl -lt 1) {
                    L ('  标记 TTL 行解析失败（值 <1），按缺省 30m：' + $bm.Name)
                    $bmTtl = $blockTtlMinutes
                    $bmTtlBad = $true
                }
            } else {
                L ('  标记 TTL 行解析失败，按缺省 30m：' + $bm.Name)
                $bmTtl = $blockTtlMinutes
                $bmTtlBad = $true
            }
        }
    } catch { }
    $bAge = [math]::Round(((Get-Date) - $bm.LastWriteTime).TotalMinutes, 1)
    if ($bAge -le $bmTtl) {
        $blockActive = $true
        $blockNote = ('BLOCKED {0} 等外部输入 {1}m/{2}m，不叫' -f $bm.Name, $bAge, $bmTtl)
    } else {
        # 12-13 #214：TTL 到期自愈——把过期标记改名为「旧-<原名>」（同目录改名，不删文件），
        # 免得标记躺在 reports 里、之后每 25 分钟走一次 ALERT 还得人来手动改。
        # 只改名不拦告警：本轮照常判停摆并走被告警逻辑；$blockMarkers 只取一次，改名后本轮不重扫。
        # 硬约束：≤TTL 绝不动；≥2 个标记一律不动（集体停摆要人看）。
        $archivedName = '旧-' + $bm.Name
        $archOk = $false
        $archErr = ''
        try {
            Rename-Item -LiteralPath $bm.FullName -NewName $archivedName -Force -ErrorAction Stop
            $archOk = $true
        } catch { $archErr = $_.Exception.Message }
        if ($archOk) {
            $blockNote = ('标记过期 {0}m（TTL {1}m），已归档为 {2}，本轮照常判' -f $bAge, $bmTtl, $archivedName)
        } else {
            $blockNote = ('标记已过 TTL（{0}m > {1}m）：{2} 归档失败（{3}），照常判' -f $bAge, $bmTtl, $bm.Name, $archErr)
        }
    }
} elseif ($blockMarkers.Count -ge 2) {
    $blockNote = ('停-*.md 出现 {0} 个 >=2，视为集体停摆，照常告警' -f $blockMarkers.Count)
}
foreach ($pat in $patterns) {
    Get-ChildItem -Path $pat -File -ErrorAction SilentlyContinue | ForEach-Object {
        if ($selfLanding -contains $_.FullName) { return }
        if ($_.Name -like '告警-停摆*') { return }
        if ($_.Name -like '停-*.md') { return }
        # 12-13 #215：归档件（旧-停-*）同样不能算落盘，否则短 TTL 标记一归档就把 silent 清零、
        # 把本该照常告警的这一轮吞掉（与 #210 的「标记不得清零 silent」同一类自我掩盖）。
        if ($_.Name -like '旧-停-*.md') { return }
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

# ---------- 12-13 设备离线降噪（#202） ----------
# 三条件同时满足才降级：① adb devices 无在线设备（4s 超时按「无设备」）② 队列无「待领」③ 最近落盘来自队列侧
# （reports\待派队列.md 或 D:\Tools\orca-env\dispatch.log）。命中时只写一行 OK offline-hold，不判停摆、
# 不叫醒、不落告警文件。任一条件消失立即走原逻辑；下面的 ALERT/wake 分支一行未动。
$offlineHold = $false
$offlineIdle = $false
try {
    $adbExe = 'D:\Android\platform-tools\adb.exe'
    $adbOut = ''
    if ($AdbDevicesOverride) {
        $adbOut = $AdbDevicesOverride
    } elseif (Test-Path -LiteralPath $adbExe) {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $adbExe
        $psi.Arguments = 'devices'
        $psi.UseShellExecute = $false
        $psi.RedirectStandardOutput = $true
        $psi.CreateNoWindow = $true
        $ap = [System.Diagnostics.Process]::Start($psi)
        if ($ap.WaitForExit(4000)) { $adbOut = $ap.StandardOutput.ReadToEnd() } else { try { $ap.Kill() } catch { } }
    }
    $onlineDev = @([regex]::Matches([string]$adbOut, '(?m)^\s*\S+\s+device\s*$')).Count
    $qFile = if ($QueueFileOverride) { $QueueFileOverride } else { Join-Path $Root 'reports\待派队列.md' }
    $queueTodo = $false
    if (Test-Path -LiteralPath $qFile) { $queueTodo = [bool](Select-String -LiteralPath $qFile -Pattern '\|\s*待领' -Quiet) }
    $queueSide = $false
    foreach ($p in @($qFile, 'D:\Tools\orca-env\dispatch.log')) {
        if (Test-Path -LiteralPath $p) {
            if ((Get-Item -LiteralPath $p).LastWriteTime.Ticks -ge $last.Ticks) { $queueSide = $true }
        }
    }
    if (($onlineDev -eq 0) -and (-not $queueTodo) -and $queueSide) { $offlineHold = $true }
    # 12-13 #205：设备离线 + 队列无待领 时，即使最近落盘不是队列侧，也只降级为 WARN 留痕（不叫醒、不落告警文件）
    if (($onlineDev -eq 0) -and (-not $queueTodo)) { $offlineIdle = $true }
} catch { }
if ($offlineHold) {
    L ('OK offline-hold 设备离线（adb 在线 0）+ 队列无待领 + 最近落盘为队列侧（{0:HH:mm}），静默 {1} 分钟属正常，不叫醒不告警' -f $last, $silent)
    exit 0
}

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
        [void]$rowsAcc.Add([pscustomobject]@{ num = $c[0]; status = $c[1]; owner = $own; cells = $c })
        [void]$lastRows.Add([pscustomobject]@{ num = $c[0]; status = $c[1]; owner = $own; cells = $c })
    }
    # 终态集合 12-12 扩到 关闭/跳过/作废/已派/撤单/结案/挂起：旧代码只认 完成|留档，
    # 于是关掉的单还挂着 owner 被反复叫（#91/#94/#96 被点过名）。
    # 12-16 再加 部分完成 / 暂停：主人让全队暂停期间队列里只剩「暂停」「部分完成」的单，
    # 旧集合把它们当未完成 → 静默满 60 分钟就 ALERT、弹窗、叫醒 bot（Orca 没开也照弹）。
    $openRows = @($rowsAcc | Where-Object {
        $_.status -notmatch '^(完成|部分完成|留档|关闭|跳过|作废|已派|撤单|不做了|结案|挂起|暂停)' -and $_.status -notmatch '作废'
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
        # 12-13 #217：BLOCKED 标记降级为 per-bot 抑制——从文件名解析归属（停-<owner名>-<事项>.md）。
        # 以前 $blockActive 是全局开关：任一支 bot 落了「等人类」标记，就把所有 bot 的直呼告警一起静音
        # （07:58:38 分身2 的标记把「直呼#193@豆包分身」也吞了）。现在直呼分支只认「该 bot 自己的标记」；
        # 主停摆判定（全局 silent）仍按 #210 口径由 $blockActive 抑制，不动。
        # 归属判定：必须带尾随连字符，否则 豆包分身 会误吃 豆包分身2 的标记；多个名称命中时取最长。
        $blockOwnedBy = @{}      # bot 标题 -> 该 bot 自己的标记文件名（同一 bot 多个取最新一个）
        $blockUnknown = @()      # 认不出归属的标记（只影响全局 silent，不静音任何单 bot）
        $knownTitles = @($all | ForEach-Object { $_.title } | Where-Object { $_ } | Sort-Object -Unique)
        foreach ($bmk in $blockMarkers) {
            $bmOwner = ''
            foreach ($kt in $knownTitles) {
                if ($bmk.Name.StartsWith('停-' + $kt + '-') -and $kt.Length -gt $bmOwner.Length) { $bmOwner = $kt }
            }
            if ($bmOwner) {
                # $blockMarkers 已按 mtime 降序，首次命中即该 bot 最新的那份标记
                if (-not $blockOwnedBy.ContainsKey($bmOwner)) { $blockOwnedBy[$bmOwner] = $bmk.Name }
            } else {
                $blockUnknown += $bmk.Name
            }
        }
        if ($blockUnknown.Count -gt 0) { L ('  BLOCKED 标记认不出归属 bot（只压全局停摆）：' + ($blockUnknown -join '、')) }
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
            if ($isBrain) { $w = ('看门狗：队列有待领单（#{0}），三支执行 bot 都闲着，但 {1} 分钟没人动。请立刻派单（bot_send.py 加 --subject 走邮件，或跑 D:\Tools\orca-env\queue_dispatch.py）；派不出去就看派单记录。' -f $nums, [int]$idleMin) }
            else { $w = ('看门狗：你名下的工单 #{0} 还没收工，但你已 {1} 分钟没有动静。还在做就继续做完并落盘；卡住了就投 handoff 说明卡在哪一步。' -f $nums, [int]$idleMin) }
            if ($DryRun) { $perbotLog[-1] += ' DRY'; continue }
            $r = & $orca agent send $live[0].orcaSessionId $w --json 2>&1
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
            # 12-17 #342：12-16 起大脑派单改走 bot_send（邮件/直发），dispatch.log 12-14 起不再写。
            # 只看 dispatch.log 的 mtime → dAge 恒 4000+ 分钟 → 每 30 分钟误报「派单没落地」（当天 08:52 / 09:52 两次）。
            # 改成取所有派单通道里最新的一次改动：旧 dispatch.log / 队列文件 / bot_send 的发送记录。
            $dl = if ($DispatchLogOverride) { $DispatchLogOverride } else { 'D:\Tools\orca-env\dispatch.log' }
            $dAge = 999
            $dChannels = @($dl)
            if (-not $DispatchLogOverride) {
                $dChannels += @((Join-Path $Root 'reports\待派队列.md'), 'D:\Tools\doubao-agent\sent-by-bot.jsonl')
            }
            foreach ($dc in $dChannels) {
                if (Test-Path -LiteralPath $dc) {
                    $da = [math]::Round(((Get-Date) - (Get-Item -LiteralPath $dc).LastWriteTime).TotalMinutes, 1)
                    if ($da -lt $dAge) { $dAge = $da }
                }
            }
            $dNums = ($dispRows | ForEach-Object { $_.num }) -join ','
            # 12-17 #342：负责人 15 分钟内在 Orca 有动静（updatedAt）→ 算「已落地」，不再当没落地叫。
            # 12-19 09:17：收严——光有动静不够（回一句废话也算落地，09:07 #724 就这样被误判）；
            # 还要 sent-by-bot.jsonl 里 8 分钟内有该 bot 带证据的回信（reports\ 路径 / 提案-编号 / md5）。
            $ownerPat2 = @{ '豆包test' = '^豆包test$'; '豆包分身2' = '^豆包分身2$'; '豆包分身' = '^豆包分身$'; 'workBuddy' = '监工|workBuddy'; '千问' = '千问' }
            $evidByTitle = @{}
            try {
                $sbP = 'D:\Tools\doubao-agent\sent-by-bot.jsonl'
                if (Test-Path -LiteralPath $sbP) {
                    $nowS = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
                    foreach ($ln in (Get-Content -LiteralPath $sbP -Tail 60 -Encoding UTF8)) {
                        if (-not $ln.Trim()) { continue }
                        try { $o = $ln | ConvertFrom-Json } catch { continue }
                        $fr = [string]$o.from
                        if (-not $fr) { continue }
                        if (($nowS - [double]$o.t) -gt 480) { continue }
                        if ([string]$o.text -match '(reports\\|提案-\d|md5\s*[0-9A-Fa-f]{6})') { $evidByTitle[$fr] = $true }
                    }
                }
            } catch { }
            # 12-25 梳理修正 #1241 的过度放宽：
            #   1) 去掉 worktree「有未提交文件/HEAD!=基线」就算落地的判断——worktree 建好后本来就有未跟踪临时文件，
            #      而且退回重交时旧提交还在，结果几乎把所有已派单永远标成「已落地」，让派单失灵的告警和直呼完全哑火。
            #   2) 回执只认「队列文件更新之后第一次看到的回执」（inbox_receipts.json 的 items.first_seen，
            #      由 agent_state.py 记录首次见到该回执 id 的时间），旧轮回执不再替退回重交的新一轮背书。
            $receiptFresh = @{}
            $qMtimeEpoch = [double]0
            try {
                if ($queueFile -and (Test-Path -LiteralPath $queueFile)) {
                    $qMtimeEpoch = [double]([DateTimeOffset](Get-Item -LiteralPath $queueFile).LastWriteTime).ToUnixTimeSeconds()
                }
            } catch { }
            try {
                $rcP = 'D:\Tools\orca-env\inbox_receipts.json'
                if (Test-Path -LiteralPath $rcP) {
                    $rc = Get-Content -LiteralPath $rcP -Raw -Encoding UTF8 | ConvertFrom-Json
                    if ($rc -and ($rc.PSObject.Properties.Name -contains 'items')) {
                        foreach ($it in @($rc.items)) {
                            $inum = [string]$it.num
                            $ifs = 0.0
                            try { $ifs = [double]$it.first_seen } catch { $ifs = 0.0 }
                            if ($inum -and $ifs -ge ($qMtimeEpoch - 5)) { $receiptFresh[$inum] = $true }
                        }
                    } elseif ($rc -and ($rc.PSObject.Properties.Name -contains 'nums')) {
                        foreach ($rn in @($rc.nums)) { if ($rn) { $receiptFresh[[string]$rn] = $true } }
                    }
                }
            } catch { }
            $landed = @{}
            foreach ($dr in $dispRows) {
                $ownTxt = [string]$dr.owner
                if (-not $ownTxt -and $dr.cells) {
                    foreach ($cell in $dr.cells) { if ($cell -match '^(豆包分身2|豆包分身|豆包test|千问|workBuddy|监工)$') { $ownTxt = $cell; break } }
                }
                if (-not $ownTxt) { continue }
                if ($receiptFresh.ContainsKey([string]$dr.num)) { $landed[$dr.num] = $ownTxt; continue }
                foreach ($t in $ownerPat2.Keys) {
                    if ($ownTxt -notmatch $ownerPat2[$t]) { continue }
                    $og = @($all | Where-Object { $_.title -eq $t })
                    if ($og.Count -eq 0) { continue }
                    $oMax = [int64](($og | Measure-Object updatedAt -Maximum).Maximum)
                    if ((($nowMs - $oMax) / 60000) -lt 8 -and $evidByTitle.ContainsKey($t)) { $landed[$dr.num] = $t }
                }
            }
            $dispActive = @($dispRows | Where-Object { -not $landed.ContainsKey($_.num) })
            $busyW = @($all | Where-Object { $_.title -ne '豆包' -and $_.state -eq 'working' }).Count
            $brainWorking = @($all | Where-Object { $_.title -eq '豆包' -and $_.state -eq 'working' }).Count -gt 0
            # #209：光看 state=working 不够——被消息唤醒进 working 但一分钟真机动作都没有，等于没人动
            # （05:03 分身2 进 working、server.log 恒 04:38:30，05:07 却判「在场1 不叫」）。
            # 产出窗口 = max(cave2\server.log, reports\*.md（排除看门狗自产物）, dispatch.log)。
            $lastProd = $null
            foreach ($pf in @((Join-Path $Root 'cave2\server.log'), 'D:\Tools\orca-env\dispatch.log')) {
                if (Test-Path -LiteralPath $pf) {
                    $t = (Get-Item -LiteralPath $pf).LastWriteTime
                    if (-not $lastProd -or $t -gt $lastProd) { $lastProd = $t }
                }
            }
            foreach ($rf in @(Get-ChildItem -Path (Join-Path $Root 'reports\*.md') -File -ErrorAction SilentlyContinue)) {
                if (($selfLanding -contains $rf.FullName) -or ($rf.Name -like '告警-停摆*')) { continue }
                $skipNonProd = $false
                foreach ($np in $nonProductLanding) { if ($rf.Name -like $np) { $skipNonProd = $true; break } }
                if ($skipNonProd) { continue }
                if (-not $lastProd -or $rf.LastWriteTime -gt $lastProd) { $lastProd = $rf.LastWriteTime }
            }
            $prodAge = 999
            if ($lastProd) { $prodAge = [math]::Round(((Get-Date) - $lastProd).TotalMinutes, 1) }
            if ($ProdAgeOverride -ge 0) { $prodAge = $ProdAgeOverride }
            $key2 = '派单闭环'
            $la2 = $null
            if ($pb[$key2]) { try { $la2 = [datetime]$pb[$key2] } catch { } }
            $cool2 = (-not $la2) -or (((Get-Date) - $la2).TotalMinutes -ge 30)
            # 12-17 #401：锁在谁手里=谁在干活（抓包/改码长任务不落 reports 产出，不误叫）
            $lockBusy = $false
            $lockHolders = @()
            try {
                $lkPath = 'D:\Tools\orca-env\.locks.json'
                if (Test-Path -LiteralPath $lkPath) {
                    $lk = Get-Content -LiteralPath $lkPath -Raw | ConvertFrom-Json
                    $epochNow = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
                    foreach ($pn in @('device', 'server')) {
                        $lo = $lk.$pn
                        if ($lo -and $lo.until -and ([double]$lo.until -gt $epochNow)) {
                            $lockBusy = $true
                            if ($lo.owner) { $lockHolders += [string]$lo.owner }
                        }
                    }
                }
            } catch { }
            $need2 = (($dispActive.Count -gt 0) -and (-not $brainWorking) -and (-not $lockBusy) -and ((($busyW -eq 0) -or ($prodAge -gt 15))) -and $dAge -gt 8 -and $cool2)
            $why2 = if ($dispActive.Count -eq 0) { '已落地' } elseif ($brainWorking) { '大脑在干活(working)' } elseif ($lockBusy) { ('持锁干活({0})' -f ($lockHolders -join '+')) } elseif ($busyW -eq 0) { '在场0' } elseif ($prodAge -gt 15) { ('在场{0}但无产出{1}m' -f $busyW, $prodAge) } else { ('在场{0}有产出{1}m' -f $busyW, $prodAge) }
            $perbotLog += ('派单闭环 已派#{0} log{1}m {2} -> {3}' -f $dNums, $dAge, $why2, $(if ($need2 -and -not $blockActive) { '叫大脑' } elseif ($need2) { 'BLOCKED 标记在位，不叫' } else { '不叫' }))
            if ($need2 -and $blockActive) { L ('  ' + $blockNote) }
            if ($need2 -and -not $DryRun -and -not $blockActive) {
                $brain = @($all | Where-Object { $_.title -eq '豆包' -and $_.orcaSessionId -notlike 'bot-group-member-*' } | Sort-Object updatedAt -Descending)
                if ($brain.Count -gt 0) {
                    $w2 = ('看门狗：队列里有已派单 #{0}，但三支执行 bot 都没在动，最近一条派单记录已 {1} 分钟没更新（dispatch.log / 队列 / bot_send 发送记录里最新的那条）——派单可能没落地。请核对派单记录和各 bot 回执，必要时用 orca agent send 直派。' -f $dNums, [int]$dAge)
                    $r2 = & $orca agent send $brain[0].orcaSessionId $w2 --json 2>&1
                    $ok2 = ($r2 | Out-String) -match '"ok"\s*:\s*true'
                    L ('  DISPATCH ALERT 已派#{0} 无人动 log{1}m -> wake {2} {3}' -f $dNums, $dAge, $brain[0].orcaSessionId.Substring(0, 8), $(if ($ok2) { 'ok' } else { 'failed' }))
                    $pb[$key2] = (Get-Date).ToString('s')
                    $pbSave = $true
                }
            }
            # #208：判到「在场 0 且 log 超阈值」时，除叫大脑外，把该单负责人也直接叫醒一次，
            # 免得告警只在大脑那一圈打转、被派的 bot 从没被叫到（05:02 已派#206 无人动就是这形态）。
            # 去重：同一单同一 bot 10 分钟内只叫一次（pb 里键 直呼#<单>@<bot>）；paused 的 bot 永不叫。
            $dwPlan = @(Get-DirectWakePlan -Rows $dispActive -Agents $all -State $pb -Now (Get-Date) `
                    -PausedTitles @($pausedBots | ForEach-Object { $_.title }))
            # 12-17 #401：同一 bot 本轮只直呼一条（多单合并成一串单号），按 bot 30 分钟冷却；旧版每单一条、10 分钟冷却，一次能刷 8 条
            $dwNumsByTitle = @{}
            foreach ($pd in $dwPlan) {
                if ($pd.why -eq 'wake') {
                    if (-not $dwNumsByTitle.ContainsKey($pd.title)) { $dwNumsByTitle[$pd.title] = @() }
                    if ($dwNumsByTitle[$pd.title] -notcontains [string]$pd.num) { $dwNumsByTitle[$pd.title] += [string]$pd.num }
                }
            }
            $dwSentTitles = @{}
            foreach ($pd in $dwPlan) {
                if ($pd.why -ne 'wake') { $perbotLog += ('直呼#{0}@{1}={2}' -f $pd.num, $pd.title, $pd.why); continue }
                $pdMark = $blockOwnedBy[$pd.title]
                # 12-13 #217：只有「该 bot 自己的标记在位」才不叫；别人的标记不再替它静音。
                if (-not $need2) { $perbotLog += ('直呼#{0}@{1}=不叫(未达阈值或BLOCKED标记在位)' -f $pd.num, $pd.title); continue }
                if ($pdMark) { $perbotLog += ('直呼#{0}@{1}=不叫(本bot自身BLOCKED标记: {2})' -f $pd.num, $pd.title, $pdMark); continue }
                if ($dwSentTitles.ContainsKey($pd.title)) { $perbotLog += ('直呼#{0}@{1}=合并入本轮已发' -f $pd.num, $pd.title); continue }
                $keyBot = '直呼@' + $pd.title
                $laBot = $null
                if ($pb[$keyBot]) { try { $laBot = [datetime]$pb[$keyBot] } catch { } }
                if ($laBot -and ((Get-Date) - $laBot).TotalMinutes -lt 30) { $perbotLog += ('直呼#{0}@{1}=bot冷却' -f $pd.num, $pd.title); continue }
                if ($DryRun) { $perbotLog += ('直呼#{0}@{1}=DRY' -f $pd.num, $pd.title); continue }
                $numTxt = ($dwNumsByTitle[$pd.title] -join ',')
                $w3 = ('看门狗：队列把你标为已派（#{0}），但最近一条派单记录已 {1} 分钟没更新、执行位也没有新产出（最近产出 {2} 分钟前）——这条派单可能没落到你这边。收到就按单开工；若你压根没收到这条单，回一条给大脑说明。' -f $numTxt, [int]$dAge, [int]$prodAge)
                $r3 = & $orca agent send $pd.sid $w3 --json 2>&1
                $ok3 = ($r3 | Out-String) -match '"ok"\s*:\s*true'
                L ('  DIRECT ALERT #{0} owner={1} log{2}m -> wake {3} {4}' -f $numTxt, $pd.title, $dAge, $pd.sid.Substring(0, 8), $(if ($ok3) { 'ok' } else { 'failed' }))
                if ($ok3) { $pb[$pd.key] = (Get-Date).ToString('s'); $pb[$keyBot] = (Get-Date).ToString('s'); $pbSave = $true; $dwSentTitles[$pd.title] = $true }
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

# ---------- 12-13 #205：离线空转只留痕（<60 分钟；超 60 分钟仍按原逻辑告警） ----------
if ($offlineIdle -and $silent -lt 60) {
    L ('WARN 停摆 {0} 分钟（最后落盘 {1:HH:mm}），设备离线 + 队列无待领：不叫醒、不落告警文件，只留痕' -f $silent, $last)
    exit 0
}

# ---------- 12-13 #210：阻塞等待标记在位 → 只留痕不叫（TTL/多标记由上方判定） ----------
if ($blockActive) {
    L $blockNote
    exit 0
}
if ($blockNote -ne '') { L ('  ' + $blockNote) }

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
        # 12-24 dsh：按会话（title）分组，不再按 agent 分组——豆包/豆包test/豆包2 都是 doubao、豆包分身/分身2 都是 doubao4，
        # 按 agent 分组会把同组其它 bot 挤掉（只叫每组第一个）；顺带过滤 paused。
        $targets = @($agents | Where-Object { $_.orcaSessionId -notlike 'bot-group-member-*' -and $_.title -ne 'Home' -and -not $_.paused } |
            Sort-Object updatedAt -Descending | Group-Object title | ForEach-Object { $_.Group[0] })
    } catch { L ('  会话现查失败，退回写死名单：' + $_.Exception.Message) }
    if ($targets.Count -eq 0) { $targets = @($Sessions | ForEach-Object { [pscustomobject]@{ agent = ''; orcaSessionId = $_ } }) }
    # 队列里没有「待领」时叫大脑没有意义（它只会白耗积分），只在有待领单时才叫它
    $queueHasTodo = $false
    $queueFile = Join-Path $Root 'reports\待派队列.md'
    if (Test-Path -LiteralPath $queueFile) { $queueHasTodo = [bool](Select-String -LiteralPath $queueFile -Pattern '\|\s*待领' -Quiet) }
    foreach ($t in $targets) {
        $sid = $t.orcaSessionId
        if ($t.state -eq 'working') { L ('  skip ' + [string]$t.title + ' ' + $sid.Substring(0, 8) + '：working 中，不打扰'); continue }
        if ($t.agent -eq 'dsh' -or $sid -eq '39903197-75ed-4b98-bd07-7082a99b9515') { L ('  skip 顾问 dsh ' + $sid.Substring(0, 8) + '：顾问不派单，不叫'); continue }
        $isBrain = ($sid -eq 'fbc5cf9a-4d14-472e-8e9c-e5a2380d675d') -or ($t.title -eq '豆包')   # 12-24 dsh：按会话认大脑（豆包test/豆包2 的 agent 也叫 doubao，不能按 agent 认）
        if ($isBrain -and -not $queueHasTodo) { L ('  skip 大脑 ' + $sid.Substring(0, 8) + '：队列无待领，不叫'); continue }
        $msg = $wakeText
        if ($isBrain) { $msg = ('看门狗：队列有待领单，但项目 {0} 分钟没有新落盘（最后 {1:HH:mm}）。请立刻派单（bot_send.py 加 --subject 走邮件，或跑 D:\Tools\orca-env\queue_dispatch.py）；派不出去就看派单记录。' -f [int]$silent, $last) }
        $r = & $orca agent send $sid $msg --json 2>&1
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