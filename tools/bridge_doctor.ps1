<#
.SYNOPSIS
  检查 Orca 桥进程是否有「同一条线跑了两个桥」——这是丢消息的常见原因。

.DESCRIPTION
  两个进程同时驱动同一个豆包/千问窗口时，会互相清空草稿、读到旧气泡，
  表现为「已发送（clicked）」之后永远等不到回答。

  每个机器人在 Orca 里有两个对话（它自己的对话、群对话），各带一个桥，
  所以同一条线有 2 个桥是正常的，不算重复。超过 2 个才报告。
  按「桥脚本所在的目录」分组，一个目录就是一条线（主豆包、每个分身、WorkBuddy、千问办公各一个目录）。
  默认只报告。加 -Fix 时每条线保留最新启动的 2 个，结束更早的。
  注意：机器人如果在两个以上的群里，每个群各有一个桥，-Fix 会把在用的清掉。
  所以只在「消息发出去一直不回」、而且 Orca 刚重启过的时候用 -Fix，并且先看一遍报告。

.EXAMPLE
  .\bridge_doctor.ps1
  .\bridge_doctor.ps1 -Fix
#>
param([switch]$Fix)

$ErrorActionPreference = "Stop"
# 每条线正常有几个桥（机器人自己的对话、群对话各一个）
$NormalCount = 2

function Get-Bridges {
    $out = @()
    foreach ($p in Get-CimInstance Win32_Process -Filter "Name='python.exe' or Name='pythonw.exe'") {
        if ($p.CommandLine -notmatch 'acp\.py') { continue }
        $script = if ($p.CommandLine -match '([\w\-]+_acp\.py)') { $matches[1] } else { 'unknown' }
        # 桥脚本所在的目录（统一成小写、去掉多余的引号），用它区分是哪一条线
        $dir = ''
        if ($p.CommandLine -match '"([^"]+_acp\.py)"') { $path = $Matches[1] }
        elseif ($p.CommandLine -match '([^\s"]+_acp\.py)') { $path = $Matches[1] }
        if ($path) { $dir = (Split-Path -Parent $path).ToLower() }
        $out += [pscustomobject]@{
            Pid     = $p.ProcessId
            Script  = $script
            Dir     = $dir
            Started = $p.CreationDate
        }
    }
    , $out
}

$bridges = Get-Bridges
if (-not $bridges) { "没有在跑的桥进程"; exit 0 }

"当前桥进程："
$bridges | Sort-Object Script, Started | ForEach-Object {
    "  pid {0,-6} {1,-16} 起 {2:MM-dd HH:mm:ss}  {3}" -f $_.Pid, $_.Script, $_.Started, $_.Dir
}

$groups = $bridges | Group-Object Dir | Where-Object { $_.Count -gt $NormalCount }
if (-not $groups) { ""; "OK：每条线最多 $NormalCount 个桥（机器人自己的对话、群对话各一个）"; exit 0 }

""
"多于 $NormalCount 个的："
$bad = 0
foreach ($g in $groups) {
    $sorted = $g.Group | Sort-Object Started -Descending
    $extra = @($sorted | Select-Object -Skip $NormalCount)
    "  {0} 共 {1} 个，保留最新的 {2} 个，多余：{3}" -f $g.Name, $g.Count, $NormalCount,
        (($extra | ForEach-Object { $_.Pid }) -join ',')
    if ($Fix) {
        foreach ($x in $extra) {
            Stop-Process -Id $x.Pid -Force -ErrorAction SilentlyContinue
            "    已结束 pid {0}" -f $x.Pid
        }
    }
    $bad += $extra.Count
}
""
if ($Fix) { "已清理 $bad 个多余的桥" } else { "发现 $bad 个多余的桥；确认 Orca 刚重启过后，加 -Fix 清理（每条线保留最新的 $NormalCount 个）" }