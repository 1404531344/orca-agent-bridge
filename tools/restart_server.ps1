<#
.SYNOPSIS
  安全重启 8770 服务端：杀光所有「真正的 server.py」进程，再起一个。

.DESCRIPTION
  教训（2026-12-08）：只按端口占用者杀，旧进程仍握着客户端已建立的连接，
  继续用旧代码服务——端口在听、日志在滚，看着却一切正常。
  另有一条：桥会把用户消息（里面常含 "server.py" 字样）作为参数传给
  dbask.py，于是进程命令行里会出现 server.py。裸 match 'server.py' 会把
  dbask 一起杀掉，必须只认「解释器后面紧跟 server.py」的形态。

.EXAMPLE
  .\restart_server.ps1            # 杀+起
  .\restart_server.ps1 -ListOnly  # 只看会杀谁
#>
param(
    [string]$Root = 'D:\WorkBuddy\2026-12-04-03-20-16',
    [int]$Port = 8770,
    [string]$Python = 'C:\Users\fz\AppData\Local\Programs\Python\Python312\pythonw.exe',
    [switch]$ListOnly,
    [switch]$NoReverse
)

$ErrorActionPreference = 'Continue'
$workDir = Join-Path $Root 'cave2'

# 解释器后面紧跟 server.py（允许带引号/路径），且命令行不是 dbask.py 那一类
$pat = '(?i)python[w]?(\.exe)?"?\s+(?:"[^"]*[\\/])?server\.py\b'

function Get-ServerProcs {
    $out = @()
    foreach ($p in Get-CimInstance Win32_Process -Filter "Name='python.exe' or Name='pythonw.exe'") {
        $cl = $p.CommandLine
        if (-not $cl) { continue }
        if ($cl -match '(?i)dbask\.py') { continue }      # 桥的子进程，正文里可能含 server.py
        if ($cl -notmatch $pat) { continue }
        $out += $p
    }
    return $out
}

$procs = @(Get-ServerProcs)
$md5 = '-'
try { $md5 = (Get-FileHash (Join-Path $workDir 'server.py') -Algorithm MD5).Hash.Substring(0, 8) } catch { }
"SERVER_PROC procs=" + $procs.Count + " file_md5=" + $md5
foreach ($p in $procs) {
    "  pid {0,-6} start={1:HH:mm:ss}" -f $p.ProcessId, $p.CreationDate
}

if ($ListOnly) { "LIST-ONLY: 未杀任何进程"; return }

foreach ($p in $procs) {
    try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop; "KILLED pid " + $p.ProcessId }
    catch { "KILL-FAILED pid " + $p.ProcessId + " : " + $_.Exception.Message }
}
Start-Sleep -Seconds 2

if (-not (Test-Path (Join-Path $workDir 'server.py'))) { "ERROR 找不到 server.py"; return }
$np = Start-Process -FilePath $Python -ArgumentList 'server.py' -WorkingDirectory $workDir -PassThru
"STARTED pid " + $np.Id

$ok = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 500
    if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { $ok = $true; break }
}
"LISTEN " + $ok + " after " + (($i + 1) * 0.5) + "s"

# 端口在听不等于「我们起的那个」在听：可能有第三个实例把端口抢了
if ($ok) {
    $owner = (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
              Select-Object -First 1).OwningProcess
    if ($owner -ne $np.Id) {
        "WARN port owner pid=" + $owner + " but started pid=" + $np.Id + " -> 有别的实例抢先"
    } else {
        "OWNER ok pid=" + $owner
    }
}
"MD5 " + (Get-FileHash (Join-Path $workDir 'server.py') -Algorithm MD5).Hash.Substring(0, 8)

if (-not $NoReverse) {
    $adb = 'D:\Android\platform-tools\adb.exe'
    if (Test-Path $adb) {
        & $adb reverse "tcp:$Port" "tcp:$Port" 2>&1 | Out-Null
        "REVERSE " + ((& $adb reverse --list) -join ' ')
    }
}