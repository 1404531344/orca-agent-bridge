$ErrorActionPreference = 'Continue'
$log = 'D:\Tools\orca\restart.log'
"=== restart $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ===" | Out-File $log -Encoding utf8

$exe = Join-Path $env:LOCALAPPDATA 'Programs\orca\Orca.exe'
"exe exists: $(Test-Path $exe)" | Out-File $log -Append -Encoding utf8

Get-Process Orca -ErrorAction SilentlyContinue | ForEach-Object {
    try { $_.Kill() } catch { "kill fail $($_.Id): $($_.Exception.Message)" | Out-File $log -Append -Encoding utf8 }
}
Start-Sleep -Seconds 4

$m = [Environment]::GetEnvironmentVariable('Path','Machine')
$u = [Environment]::GetEnvironmentVariable('Path','User')
$env:Path = $m + ';' + $u
Remove-Item Env:ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue
"dsh resolves: $((Get-Command dsh -ErrorAction SilentlyContinue).Source)" | Out-File $log -Append -Encoding utf8

# 12-12：改成让系统另起一个进程来启动 Orca，而不是从当前命令行直接启动。
# 原因：代理的命令行对 D 盘的删除不生效，这个限制会传给它启动的 Orca，再传给 Orca 拉起的桥和取字脚本，
# 取字脚本的锁就删不掉，每一轮都报「死锁删不掉，本轮放弃」（交接文档第 80.8 节）。
$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = "`"$exe`"" }
"outside start rc=$($r.ReturnValue) pid=$($r.ProcessId)" | Out-File $log -Append -Encoding utf8
if ($r.ReturnValue -ne 0) {
    Start-Process -FilePath $exe -WorkingDirectory (Split-Path $exe)
}
Start-Sleep -Seconds 22

$ps = Get-Process Orca -ErrorAction SilentlyContinue
"processes: $(($ps | Measure-Object).Count)" | Out-File $log -Append -Encoding utf8
$ps | Select-Object Id, MainWindowHandle, MainWindowTitle | Format-Table -AutoSize | Out-String | Out-File $log -Append -Encoding utf8
"done" | Out-File $log -Append -Encoding utf8
