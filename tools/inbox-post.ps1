<#
.SYNOPSIS
  往 reports\inbox\<收件人> 落一条任务，并打印一行群消息模板（不自动发群）。
.DESCRIPTION
  口径见 D:\doubaoWork\Orca协作-投递口径.md 第四节。
  文件名 NNNN-<主题>.md，四位编号在收件人目录里自增；收件人处理完写 NNNN.ack。
.EXAMPLE
  .\inbox-post.ps1 -To 手 -Subject 走位复测 -BodyFile D:\tmp\单.md
.EXAMPLE
  .\inbox-post.ps1 -To 监工 -Subject 台账复核 -Body "看 WO-22 第 2 条。"
#>
param(
    [Parameter(Mandatory = $true)][string]$To,
    [Parameter(Mandatory = $true)][string]$Subject,
    [string]$Body,
    [string]$BodyFile,
    [string]$From = '主人',
    [string]$Inbox = '',
    [switch]$Force
)

$ErrorActionPreference = 'Continue'

# 没给 -Inbox 就先找当前目录下的 reports\inbox；再没有就报错，不猜。
if (-not $Inbox) {
    $cand = Join-Path (Get-Location).Path 'reports\inbox'
    if (Test-Path -LiteralPath $cand) { $Inbox = $cand }
}
if (-not $Inbox) {
    Write-Output "FAILED 没指定信箱目录：用 -Inbox <目录>，或先 cd 到含 reports\inbox 的项目目录"
    exit 1
}
if (-not (Test-Path -LiteralPath $Inbox)) {
    Write-Output "FAILED inbox 不存在：$Inbox"
    exit 1
}

# 正文：BodyFile 优先
$text = ''
if ($BodyFile) {
    if (-not (Test-Path -LiteralPath $BodyFile)) { Write-Output "FAILED 正文文件不存在：$BodyFile"; exit 1 }
    $text = [IO.File]::ReadAllText($BodyFile, [Text.UTF8Encoding]::new($false))
} elseif ($Body) {
    $text = $Body
}
if (-not $text.Trim()) { Write-Output "FAILED 没有正文：给 -Body 或 -BodyFile"; exit 1 }

# 收件人目录
$box = Join-Path $Inbox $To
if (-not (Test-Path -LiteralPath $box)) { New-Item -ItemType Directory -Path $box | Out-Null }

# 同主题未 ack 就不重复投
$safe = ($Subject -replace '[\\/:*?"<>|\r\n]', '_').Trim()
if ($safe.Length -gt 40) { $safe = $safe.Substring(0, 40) }
$exist = Get-ChildItem -LiteralPath $box -Filter '*.md' -File -ErrorAction SilentlyContinue |
    Where-Object { $_.BaseName -match '^\d{4}-' -and $_.BaseName.Substring(5) -eq $safe }
foreach ($f in $exist) {
    $num = $f.BaseName.Substring(0, 4)
    if (-not (Test-Path -LiteralPath (Join-Path $box "$num.ack"))) {
        if (-not $Force) {
            Write-Output "SKIP 已有一条未 ack 的同主题件：$($f.Name)（确认要再发一条就加 -Force）"
            exit 2
        }
    }
}

# 编号
$max = 0
Get-ChildItem -LiteralPath $box -Filter '*.md' -File -ErrorAction SilentlyContinue | ForEach-Object {
    if ($_.BaseName -match '^(\d{4})-') {
        $n = [int]$Matches[1]
        if ($n -gt $max) { $max = $n }
    }
}
$num = '{0:D4}' -f ($max + 1)
$name = "$num-$safe.md"
$path = Join-Path $box $name

$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
$content = @"
# $num $Subject

- 时间：$stamp
- 发件人：$From
- 收件人：$To
- 回执：处理完在本目录写 $num.ack（时间 + 结论），原件不删

---

$($text.Trim())

"@
[IO.File]::WriteAllText($path, ($content -replace "`r?`n", "`r`n"), [Text.UTF8Encoding]::new($false))

$rel = $path.Replace($Inbox, '').TrimStart('\')
$msg = "$num 已落盘：$Subject；文件 reports\inbox\$rel；结论只认磁盘。"

Write-Output "OK $path"
Write-Output "群消息模板（$($msg.Length) 字）："
Write-Output $msg
if ($msg.Length -gt 200) { Write-Output "WARN 超过 200 字，手动压到路径 + 下一步" }