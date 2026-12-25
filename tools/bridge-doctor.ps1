<#
.SYNOPSIS
  只读总览各豆包/WorkBuddy/千问桥的进程、CDP 端口、原生窗口登记和最近日志异常（不清理进程）。

.DESCRIPTION
  与 bridge_doctor.ps1（下划线版）分工：
    - 本文件（连字符 bridge-doctor.ps1）：只读体检，看进程/端口/窗口登记/日志异常；
    - bridge_doctor.ps1（下划线）：查/清「同一父进程下重复桥」和「孤儿桥」（带 -Fix）。
  注意：豆包的会话首轮/续用存在 session-registry.db（sessions 表），不再使用 bot_inited.json；
  bot_inited.json 仅千问/WorkBuddy 桥仍在使用。

.EXAMPLE
  .\bridge-doctor.ps1
.EXAMPLE
  .\bridge-doctor.ps1 -Minutes 30
#>
param(
    [int]$Minutes = 10,
    # 桥的部署根目录；默认与 install.cmd 一致，换过 -DeployRoot 的机器也传同一个值。
    [string]$DeployRoot = 'D:\Tools'
)

$ErrorActionPreference = 'Continue'
$since = (Get-Date).AddMinutes(-$Minutes)

$clone2Dir = Join-Path $DeployRoot 'doubao-clones\豆包分身2\bridge'
$bridges = @(
    @{ Name = '豆包';      Script = 'doubao_acp.py'; Port = 9222; Dir = (Join-Path $DeployRoot 'doubao-agent'); DbDir = (Join-Path $DeployRoot 'db\v2'); Kind = 'doubao' },
    @{ Name = 'WorkBuddy'; Script = 'wb_acp.py';    Port = 9223; Dir = (Join-Path $DeployRoot 'wb-agent');      DbDir = (Join-Path $DeployRoot 'wb-agent'); Kind = 'other' },
    @{ Name = '千问办公';  Script = 'qw_acp.py';    Port = 9225; Dir = (Join-Path $DeployRoot 'qw-office');     DbDir = (Join-Path $DeployRoot 'qw-office'); Kind = 'other' }
)
if (Test-Path -LiteralPath $clone2Dir) {
    $bridges += @{ Name = '豆包分身2'; Script = 'doubao_acp.py'; Port = 9228; Dir = $clone2Dir; DbDir = $clone2Dir; Kind = 'doubao' }
}

# 桥可能由 Orca 按需拉起、空闲就退出（命令行里带完整脚本路径才算，避免主豆包把分身2进程算进来）。
$procs = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -match '(doubao|wb|qw)_acp\.py' })
$rows = @()

foreach ($b in $bridges) {
    $wantPath = Join-Path $b.Dir $b.Script
    $ps = @($procs | Where-Object { $_.CommandLine -and $_.CommandLine.Contains($b.Script) -and $_.CommandLine.Contains($b.Dir) })
    if ($ps.Count -gt 0) {
        $pidTxt = (($ps | ForEach-Object { "pid=$($_.ProcessId)" }) -join ', ') + "（共 $($ps.Count) 个）"
    } else {
        $pidTxt = '未拉起（空闲，或经启动器按需运行）'
    }
    $listen = $false
    try { $listen = [bool](Get-NetTCPConnection -LocalPort $b.Port -State Listen -ErrorAction Stop) } catch { $listen = $false }
    $rows += [pscustomobject]@{
        应用   = $b.Name
        进程   = $pidTxt
        CDP    = if ($listen) { "$($b.Port) 通" } else { "$($b.Port) 不通（未开/未启动）" }
        目录   = $b.Dir
    }
}

$rows | Format-Table -AutoSize | Out-String -Width 200 | Write-Output

Write-Output '== 会话与窗口状态（豆包看 bridge_windows 原生窗口登记；首轮/续用存于 session-registry.db） =='
foreach ($b in $bridges) {
    if ($b.Kind -eq 'doubao') {
        $bwDir = Join-Path $b.DbDir 'bridge_windows'
        $regCount = 0; $nativeCount = 0
        if (Test-Path -LiteralPath $bwDir) {
            foreach ($f in (Get-ChildItem -LiteralPath $bwDir -Filter '*.json' -File -ErrorAction SilentlyContinue)) {
                $regCount++
                try {
                    $j = Get-Content -LiteralPath $f.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
                    if ($j.native -eq $true) { $nativeCount++ }
                } catch { }
            }
        }
        $stops = @(Get-ChildItem -LiteralPath $b.DbDir -Filter '*.stop' -File -ErrorAction SilentlyContinue).Count
        Write-Output ("  {0}  登记窗口 {1} 个（其中原生窗口 native=True：{2} 个），残留 .stop 标记 {3} 个；会话映射库：{4}" -f `
            $b.Name, $regCount, $nativeCount, $stops, (Join-Path $b.Dir 'session-registry.db'))
    } else {
        $f = Join-Path $b.Dir 'bot_inited.json'
        if (Test-Path -LiteralPath $f) {
            try {
                $m = Get-Content -LiteralPath $f -Raw -Encoding UTF8 | ConvertFrom-Json
                foreach ($k in $m.PSObject.Properties.Name) {
                    Write-Output ("  {0}  {1}  自 {2}" -f $b.Name, $k, $m.$k)
                }
            } catch {
                Write-Output ("  {0}  bot_inited.json 解析失败：{1}" -f $b.Name, $_.Exception.Message)
            }
        } else {
            Write-Output ("  {0}  没有 bot_inited.json（下次会是首轮，会新建对话）" -f $b.Name)
        }
    }
}

Write-Output "== 最近 $Minutes 分钟日志异常 =="
$bad = 0
foreach ($b in $bridges) {
    $log = Join-Path $b.Dir 'bridge.log'
    if (-not (Test-Path -LiteralPath $log)) { Write-Output ("  {0}  没有 bridge.log（日志也可能在 dbask 目录）" -f $b.Name); continue }
    $hits = @()
    foreach ($line in (Get-Content -LiteralPath $log -Encoding UTF8 -Tail 800 -ErrorAction SilentlyContinue)) {
        if ($line -notmatch 'Traceback|ERROR|FAILED|异常|失败|not found') { continue }
        if ($line -match '^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})') {
            $t = [datetime]::MinValue
            if ([datetime]::TryParse($Matches[1], [ref]$t) -and $t -lt $since) { continue }
        }
        $hits += $line
    }
    if ($hits.Count -gt 0) {
        $bad += $hits.Count
        Write-Output ("  {0}  {1} 行；最后一条：" -f $b.Name, $hits.Count)
        Write-Output ('    ' + $hits[-1])
    } else {
        Write-Output ("  {0}  无" -f $b.Name)
    }
}

Write-Output '== 结论 =='
$down = @($rows | Where-Object { $_.CDP -like '*不通*' })
if ($down.Count -eq 0 -and $bad -eq 0) {
    Write-Output '  列出的桥 CDP 端口都通，最近日志无异常。'
} elseif ($down.Count -gt 0) {
    Write-Output ('  CDP 端口不通的应用：' + (($down | ForEach-Object { $_.应用 }) -join '、') + '（未开调试端口启动或该应用当前没运行）')
} else {
    Write-Output '  端口正常，但日志有异常行，看上面最后一条。'
}
