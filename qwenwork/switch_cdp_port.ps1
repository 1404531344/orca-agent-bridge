<#
Switch QwenWorkCN to a free CDP port.

WHY THIS SCRIPT EXISTS
  When the current CDP port is held by a "ghost listener" (netstat shows
  LISTENING for a pid that tasklist says does not exist), the app cannot bind
  the port no matter how many times you restart it. bind() fails with
  WinError 10013 and there is no process to kill. Switching port is the only fix.

WHY A SCHEDULED TASK
  If you run this from inside the QwenWork chat window, this script is a child
  of the very app it has to kill: it dies before it can relaunch anything, and
  the app stays closed. The task runs outside that process tree, in your
  interactive desktop session, so the window comes back normally.

USAGE
  powershell -NoProfile -ExecutionPolicy Bypass -File switch_cdp_port.ps1 -Port 9225
  powershell ... -File switch_cdp_port.ps1 -Port 9225 -Plan    # dry run, changes nothing

WHAT IT DOES
  1. stop stale qw_acp.py bridges - an already-running bridge holds the OLD port
     in memory and force-restarts the app on that old port right after you
     restart it. This is the #1 reason "I restarted but nothing changed".
  2. stop QwenWorkCN / qwenworkhelper ONE PID AT A TIME and verify the count
     reaches 0. A batched `Get-Process | Stop-Process -Force` can silently
     no-op (observed: 12 processes left, no error).
  3. start Launcher.exe with --remote-debugging-port=<Port>
  4. poll http://127.0.0.1:<Port>/json/version until it answers

LOG: %TEMP%\qw-switch-port.log
#>
param(
    [int]$Port = 9225,
    [switch]$Detached,
    [switch]$Plan
)

$ErrorActionPreference = 'Continue'
$log = Join-Path $env:TEMP 'qw-switch-port.log'

function L($m) {
    $line = '{0}  {1}' -f (Get-Date -Format 'HH:mm:ss'), $m
    Write-Host $line
    $line | Out-File -LiteralPath $log -Append -Encoding utf8
}

# ---------- helpers ----------
function Get-AncestorNames {
    $names = @()
    $curPid = $PID
    for ($i = 0; $i -lt 12; $i++) {
        $p = Get-CimInstance Win32_Process -Filter "ProcessId=$curPid" -ErrorAction SilentlyContinue
        if (-not $p) { break }
        $parent = $p.ParentProcessId
        if (-not $parent -or $parent -eq 0) { break }
        $pp = Get-CimInstance Win32_Process -Filter "ProcessId=$parent" -ErrorAction SilentlyContinue
        if (-not $pp) { break }
        $names += $pp.Name
        $curPid = $parent
    }
    return $names
}

function Get-AppPids {
    @(Get-CimInstance Win32_Process -Filter "Name='QwenWorkCN.exe' or Name='qwenworkhelper.exe'" -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty ProcessId)
}

function Get-StaleBridgePids {
    @(Get-CimInstance Win32_Process -Filter "Name like '%python%'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -match 'qw_acp' } |
        Select-Object -ExpandProperty ProcessId)
}

function Find-Launcher {
    $candidates = @(
        (Join-Path $env:ProgramFiles 'QwenWorkCN\Launcher.exe'),
        (Join-Path ${env:ProgramFiles(x86)} 'QwenWorkCN\Launcher.exe')
    )
    foreach ($c in $candidates) { if ($c -and (Test-Path -LiteralPath $c)) { return $c } }
    $hit = Get-ChildItem -Path $env:ProgramFiles -Filter 'Launcher.exe' -Recurse -Depth 2 -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -match 'QwenWorkCN' } | Select-Object -First 1
    if ($hit) { return $hit.FullName }
    return $null
}

# ---------- self-detach ----------
$ancestors = Get-AncestorNames
$insideApp = ($ancestors -join ',') -match 'QwenWorkCN|qwenworkhelper'

if ($insideApp -and -not $Detached -and -not $Plan) {
    $tn = 'QwenWork-SwitchCDPPort'
    $tr = 'powershell -NoProfile -ExecutionPolicy Bypass -File "{0}" -Port {1} -Detached' -f $PSCommandPath, $Port
    L ('running inside QwenWorkCN; detaching via scheduled task ' + $tn)
    schtasks /create /tn $tn /tr $tr /sc once /st 23:59 /f | Out-Null
    $run = schtasks /run /tn $tn 2>&1
    L ('  task run: ' + (($run | Out-String).Trim()))
    L ('  the app will be restarted by the task; this session will be cut. log: ' + $log)
    return
}

# ---------- dry run ----------
if ($Plan) {
    L '=== PLAN (no changes) ==='
    L ('  ancestors        : ' + (($ancestors | Select-Object -First 4) -join ' <- '))
    L ('  inside QwenWorkCN: ' + [bool]$insideApp)
    L ('  target port      : ' + $Port)
    L ('  stale bridges    : ' + ((Get-StaleBridgePids) -join ','))
    L ('  app pids         : ' + ((Get-AppPids) -join ','))
    L ('  launcher         : ' + (Find-Launcher))
    $inUse = $false
    try { $v = Invoke-RestMethod ("http://127.0.0.1:{0}/json/version" -f $Port) -TimeoutSec 3; $inUse = $true; L ('  port ' + $Port + ' already answers: ' + $v.Browser) } catch { }
    if (-not $inUse) { L ('  port ' + $Port + ' not answering yet') }
    return
}

# ---------- 1. stale bridges ----------
L '=== 1/4 stop stale qw bridges ==='
foreach ($bp in (Get-StaleBridgePids)) {
    try { Stop-Process -Id $bp -Force -ErrorAction Stop; L ('  kill ok   ' + $bp) }
    catch { L ('  kill fail ' + $bp + ' : ' + $_.Exception.Message) }
}
Start-Sleep -Seconds 2

# ---------- 2. app (per pid, verified) ----------
L '=== 2/4 stop QwenWorkCN ==='
$ids = Get-AppPids
L ('  target pids: ' + ($ids -join ','))
foreach ($one in $ids) {
    try { Stop-Process -Id $one -Force -ErrorAction Stop; L ('  kill ok   ' + $one) }
    catch { L ('  kill fail ' + $one + ' : ' + $_.Exception.Message) }
}

$left = 99
for ($i = 1; $i -le 20; $i++) {
    Start-Sleep -Seconds 1
    $left = (Get-AppPids).Count
    if ($left -eq 0) { break }
}
L ('  remaining: ' + $left)

if ($left -ne 0) {
    L '  fallback: taskkill /F /T'
    $r = & taskkill /F /T /IM QwenWorkCN.exe 2>&1
    L ('  ' + (($r | Out-String).Trim() -replace "`r?`n", ' | '))
    Start-Sleep -Seconds 4
    $left = (Get-AppPids).Count
    L ('  remaining after fallback: ' + $left)
}
if ($left -ne 0) {
    L 'ABORT: could not stop the app, port not switched'
    return
}

# ---------- 3. launch ----------
L '=== 3/4 launch with new port ==='
$exe = Find-Launcher
if (-not $exe) { L 'ABORT: Launcher.exe not found under Program Files\QwenWorkCN'; return }
L ('  ' + $exe)
Start-Process -FilePath $exe -ArgumentList ('--remote-debugging-port=' + $Port), '--remote-allow-origins=*'
Start-Sleep -Seconds 2

# ---------- 4. verify ----------
L '=== 4/4 verify ==='
$ok = $false
for ($i = 1; $i -le 45; $i++) {
    Start-Sleep -Seconds 2
    try {
        $v = Invoke-RestMethod ("http://127.0.0.1:{0}/json/version" -f $Port) -TimeoutSec 3
        L ('  OK port ' + $Port + ' try=' + $i + ' browser=' + $v.Browser)
        $ok = $true
        break
    } catch { }
}
if (-not $ok) { L ('  FAILED: port ' + $Port + ' not listening within 90s') }

# tidy up the task that launched us
if ($Detached) { schtasks /delete /tn 'QwenWork-SwitchCDPPort' /f 2>&1 | Out-Null }
L '=== done ==='