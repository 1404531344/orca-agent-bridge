<#
.SYNOPSIS
  检查 Orca 桥进程是否有「同一条线跑了两个桥」——这是丢消息的常见原因。

.DESCRIPTION
  两个进程驱动同一个豆包/千问窗口时，会互相清空草稿、读到旧气泡，
  表现为「已发送（clicked）」之后永远等不到回答。

  按「脚本 + 端口」分组；同组多于一个即为重复。默认只报告，
  加 -Fix 时保留最新启动的那个（Orca 后拉起的才是它在用的），结束其余。

.EXAMPLE
  .\bridge_doctor.ps1
  .\bridge_doctor.ps1 -Fix
#>
param([switch]$Fix)

$ErrorActionPreference = "Stop"
$ports = 9222, 9225, 9227

function Get-Bridges {
    $out = @()
    foreach ($p in Get-CimInstance Win32_Process -Filter "Name='python.exe' or Name='pythonw.exe'") {
        if ($p.CommandLine -notmatch 'acp\.py') { continue }
        $script = if ($p.CommandLine -match '([\w\-]+_acp\.py)') { $matches[1] } else { 'unknown' }
        $port = $null
        $conn = Get-NetTCPConnection -OwningProcess $p.ProcessId -ErrorAction SilentlyContinue |
            Where-Object { $_.RemotePort -in $ports } | Select-Object -First 1
        if ($conn) { $port = $conn.RemotePort }
        $out += [pscustomobject]@{
            Pid     = $p.ProcessId
            Script  = $script
            Port    = $port
            Started = $p.CreationDate
        }
    }
    , $out
}

$bridges = Get-Bridges
if (-not $bridges) { "没有在跑的桥进程"; exit 0 }

"当前桥进程："
$bridges | Sort-Object Script, Started | ForEach-Object {
    "  pid {0,-6} {1,-16} :{2,-5} 起 {3:HH:mm:ss}" -f $_.Pid, $_.Script, ($_.Port -as [string]), $_.Started
}

$groups = $bridges | Group-Object { "{0}:{1}" -f $_.Script, $_.Port } | Where-Object { $_.Count -gt 1 }
if (-not $groups) { ""; "OK：每条线只有一个桥"; exit 0 }

""
"重复：" 
$bad = 0
foreach ($g in $groups) {
    $sorted = $g.Group | Sort-Object Started -Descending
    $keep = $sorted[0]
    "  {0} 共 {1} 个，保留 pid {2}（最新），多余：{3}" -f $g.Name, $g.Count, $keep.Pid,
        (($sorted | Select-Object -Skip 1 | ForEach-Object { $_.Pid }) -join ',')
    if ($Fix) {
        foreach ($x in ($sorted | Select-Object -Skip 1)) {
            Stop-Process -Id $x.Pid -Force -ErrorAction SilentlyContinue
            "    已结束 pid {0}" -f $x.Pid
        }
    }
    $bad += $g.Count - 1
}
""
if ($Fix) { "已清理 $bad 个重复桥" } else { "发现 $bad 个重复桥；加 -Fix 清理（保留最新）" }