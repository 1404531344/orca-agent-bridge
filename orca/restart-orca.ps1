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

Start-Process -FilePath $exe -WorkingDirectory (Split-Path $exe)
Start-Sleep -Seconds 22

$ps = Get-Process Orca -ErrorAction SilentlyContinue
"processes: $(($ps | Measure-Object).Count)" | Out-File $log -Append -Encoding utf8
$ps | Select-Object Id, MainWindowHandle, MainWindowTitle | Format-Table -AutoSize | Out-String | Out-File $log -Append -Encoding utf8
"done" | Out-File $log -Append -Encoding utf8
