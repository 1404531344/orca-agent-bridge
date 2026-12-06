# 给千问办公的快捷方式加上调试端口参数（可重复运行）。
# 这样平时双击打开就自带端口，Orca 不用再重启它。只改「目标指向千问办公启动器」的快捷方式。
param([string]$Arguments = '--remote-debugging-port=9224 --remote-allow-origins=*')
$ErrorActionPreference = 'Stop'
$sh = New-Object -ComObject WScript.Shell
$dirs = @("$env:PUBLIC\Desktop", [Environment]::GetFolderPath('Desktop'),
    "$env:APPDATA\Microsoft\Windows\Start Menu\Programs", "$env:ProgramData\Microsoft\Windows\Start Menu\Programs",
    "$env:APPDATA\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar") | Where-Object { Test-Path $_ }
$changed = 0; $same = 0; $denied = @()
$backupDir = Join-Path $PSScriptRoot 'shortcut-backup'
New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
foreach ($d in $dirs) {
    Get-ChildItem -LiteralPath $d -Filter *.lnk -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
        $l = $sh.CreateShortcut($_.FullName)
        if ($l.TargetPath -notmatch '\\QwenWorkCN\\(Launcher|[^\\]+\\QwenWorkCN)\.exe$') { return }
        if ($l.Arguments -match '--remote-debugging-port=9224') { $same++; return }
        # 备份不放在快捷方式旁边（公共桌面不允许写入），统一放到工具目录
        $safe = ($_.FullName -replace '[\\:]', '_')
        Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $backupDir $safe) -Force
        try {
            $l.Arguments = (($l.Arguments + ' ' + $Arguments).Trim())
            $l.Save()
        } catch { $denied += $_.FullName; return }
        $changed++
        "已加参数: $($_.FullName)  ->  [$($l.Arguments)]"
    }
}
"完成：改动 $changed 个，本来就带端口的 $same 个，没有权限改的 $($denied.Count) 个。"
$denied | ForEach-Object { "   无权限: $_" }
