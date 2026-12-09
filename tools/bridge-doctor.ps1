<#
.SYNOPSIS
  一次看清三个桥（豆包 / WorkBuddy / 千问办公）的状态：进程、CDP 端口、窗口锁、
  会话标记、最近日志异常。只读，不动任何进程。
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

$bridges = @(
    @{ Name = '豆包';     Script = 'doubao_acp.py'; Port = 9222; Dir = (Join-Path $DeployRoot 'doubao-agent') },
    @{ Name = 'WorkBuddy'; Script = 'wb_acp.py';    Port = 9223; Dir = (Join-Path $DeployRoot 'wb-agent') },
    @{ Name = '千问办公'; Script = 'qw_acp.py';    Port = 9225; Dir = (Join-Path $DeployRoot 'qw-office') }
)

# 桥可能由 Orca 按需拉起、空闲就退出（命令行里带 *_acp.py 就算），所以不限进程名。
$procs = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -match "(doubao|wb|qw)_acp\.py" })
$rows = @()

foreach ($b in $bridges) {
    $p = $procs | Where-Object { $_.CommandLine -and $_.CommandLine.Contains($b.Script) } | Select-Object -First 1
    $pidTxt = if ($p) { "pid=$($p.ProcessId)" + '  ' + $p.CreationDate.ToString('MM-dd HH:mm:ss') } else { '未拉起（空闲）' }
    $listen = $false
    try { $listen = [bool](Get-NetTCPConnection -LocalPort $b.Port -State Listen -ErrorAction Stop) } catch { $listen = $false }
    $lock = Join-Path $b.Dir 'window.lock'
    $lockTxt = if (Test-Path -LiteralPath $lock) { 'lock ' + (Get-Item -LiteralPath $lock).LastWriteTime.ToString('HH:mm:ss') } else { '无 lock' }
    $rows += [pscustomobject]@{
        应用      = $b.Name
        进程      = $pidTxt
        CDP       = if ($listen) { "$($b.Port) 通" } else { "$($b.Port) 不通" }
        窗口锁    = $lockTxt
    }
}

$rows | Format-Table -AutoSize | Out-String -Width 200 | Write-Output

Write-Output '== 会话标记（首轮 / 续用） =='
foreach ($b in $bridges) {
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

Write-Output "== 最近 $Minutes 分钟日志异常 =="
$bad = 0
foreach ($b in $bridges) {
    $log = Join-Path $b.Dir 'bridge.log'
    if (-not (Test-Path -LiteralPath $log)) { Write-Output ("  {0}  没有 bridge.log" -f $b.Name); continue }
    # 只算窗口期内的行：行首带 yyyy-MM-dd HH:mm:ss 的按时间比，没带时间的也算（宁可多看一条）。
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
    Write-Output '  三个桥进程与端口都在，最近日志无异常。'
} elseif ($down.Count -gt 0) {
    Write-Output ('  应用端口不通：' + (($down | ForEach-Object { $_.应用 }) -join '、') + '（该应用没带调试端口启动，session/new 会失败）')
} else {
    Write-Output '  进程端口正常，但日志有异常行，看上面最后一条。'
}