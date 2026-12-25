<#
.SYNOPSIS
  检查并清理「同一启动父进程下挂了多个同名桥进程」以及「父进程已退出的孤儿桥进程」。

.DESCRIPTION
  多机器人同时干活时，同一份 doubao_acp.py 会被多个 Orca 机器人各自的 doubao.exe --acp /
  doubao4.exe --acp 启动器（父 shim）拉起多个进程——它们父进程各不相同、各管各的机器人，
  都是正常的，绝不能按「同目录超过 2 个」去杀！
  （旧版按目录数 >2 判多余，在豆包/豆包2/豆包test 同跑时，加 -Fix 会误杀正在干活的正常桥。）

  真正会互相清草稿、抢气泡的是：
    1. 同一个父进程（同一个 ACP 启动器）下面挂了多个同名 *_acp.py 进程；
    2. 父进程（启动它的 shim/Orca 进程）已经不在的孤儿桥进程。

  想只读查看各桥端口/原生窗口数/最近日志异常（不清理进程），用同目录的 bridge-doctor.ps1（连字符版）。

.PARAMETER Fix
  实际结束孤儿桥与同父重复桥（默认只列出来，不动进程）。保留每组最新启动的 1 个非孤儿进程。

.PARAMETER MaxPerParent
  同一父进程下允许保留的同名桥进程上限，默认 1。

.EXAMPLE
  .\bridge_doctor.ps1           # 只读检查
.EXAMPLE
  .\bridge_doctor.ps1 -Fix      # 清理孤儿桥与同父重复桥（不会误杀别的机器人的桥）
#>
param(
    [switch]$Fix,
    [ValidateRange(1, 20)]
    [int]$MaxPerParent = 1
)

$ErrorActionPreference = 'Continue'
$all = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
$liveIds = @{}
foreach ($p in $all) { $liveIds[[int]$p.ProcessId] = $true }

$procs = @($all | Where-Object { $_.CommandLine -and $_.CommandLine -match '(doubao|wb|qw)_acp\.py' })

Write-Output ("== 当前桥进程：共 {0} 个，分属 {1} 个不同启动父进程（不同机器人/会话各一个父进程是正常的） ==" -f `
    $procs.Count, @($procs | Select-Object -ExpandProperty ParentProcessId -Unique).Count)

foreach ($g in ($procs | Group-Object {
    $m = [regex]::Match($_.CommandLine, '([A-Za-z]:\\[^\s"]*?[\\/](?:doubao|wb|qw)_acp\.py)')
    if ($m.Success) { $m.Groups[1].Value } else { $_.CommandLine }
})) {
    $parentIds = @($g.Group | Select-Object -ExpandProperty ParentProcessId -Unique)
    Write-Output ("  目录/脚本 {0}：{1} 个进程（父进程数 {2}）" -f $g.Name, $g.Count, $parentIds.Count)
}

$toKill = New-Object System.Collections.ArrayList

Write-Output ''
Write-Output '== 父进程已退出的孤儿桥 =='
$orphans = @($procs | Where-Object { -not $liveIds.ContainsKey([int]$_.ParentProcessId) })
if ($orphans.Count -eq 0) {
    Write-Output '  无'
} else {
    foreach ($o in $orphans) {
        Write-Output ("  [孤儿] pid={0} 父pid={1}（已退出） 启动={2}" -f $o.ProcessId, $o.ParentProcessId, $o.CreationDate)
        [void]$toKill.Add($o)
    }
}

Write-Output ''
Write-Output ("== 同一父进程下的重复桥（同父超过 $MaxPerParent 个） ==")
$dupGroups = @($procs | Group-Object {
    $m = [regex]::Match($_.CommandLine, '([^\\/\s"]*(?:doubao|wb|qw)_acp\.py)')
    $sname = if ($m.Success) { $m.Groups[1].Value } else { 'acp' }
    '{0}|{1}' -f $_.ParentProcessId, $sname
} | Where-Object { $_.Count -gt $MaxPerParent })

if ($dupGroups.Count -eq 0) {
    Write-Output '  无'
} else {
    foreach ($g in $dupGroups) {
        $sorted = @($g.Group | Sort-Object CreationDate -Descending)
        $keep = $sorted[0]
        Write-Output ("  父进程 {0} 下保留最新 pid={1}，多余 {2} 个：" -f ($g.Group[0].ParentProcessId), $keep.ProcessId, ($sorted.Count - 1))
        foreach ($extra in $sorted[$MaxPerParent..($sorted.Count - 1)]) {
            # 不杀孤儿列表已收过的
            if ($toKill | Where-Object { $_.ProcessId -eq $extra.ProcessId }) { continue }
            Write-Output ("    [多余] pid={0} 启动={1}" -f $extra.ProcessId, $extra.CreationDate)
            [void]$toKill.Add($extra)
        }
    }
}

Write-Output ''
Write-Output ("DUPLICATE_BRIDGES={0}" -f $toKill.Count)
if ($toKill.Count -eq 0) {
    Write-Output '结论：没有孤儿桥或同父重复桥，不需要清理。（多机器人各带一个桥是正常的）'
    exit 0
}

if (-not $Fix) {
    Write-Output ("发现 {0} 个可清理的桥进程。确认要清理请加 -Fix 重新运行。" -f $toKill.Count)
    exit 0
}

foreach ($k in $toKill) {
    Write-Output ("结束进程 pid={0} ..." -f $k.ProcessId)
    try { Stop-Process -Id $k.ProcessId -Force -ErrorAction Stop } catch {
        Write-Warning ("结束 pid={0} 失败：{1}" -f $k.ProcessId, $_.Exception.Message)
    }
}
Write-Output '清理完成。'
