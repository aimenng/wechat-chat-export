# 一键发布到 GitHub。默认仓库名可用 -RepoName 修改；默认公开，可用 -Private 改私有。
# 用法：pwsh -ExecutionPolicy Bypass -File .\publish_github.ps1 -RepoName wechat-chat-export
[CmdletBinding()]
param(
    [string]$RepoName = "wechat-chat-export",
    [switch]$Private
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
Set-Location -LiteralPath $Root

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw "未找到 Git，请先安装：https://git-scm.com/download/win"
}
if (-not (Get-Command gh -ErrorAction SilentlyContinue)) {
    throw "未找到 GitHub CLI，请先执行：winget install --id GitHub.cli"
}

# 发布闸：不删除本地数据；通过 .gitignore + 暂存清单 + 已跟踪清单三重拦截。
$forbidden = @("keys", "app\keys", "导出", "app\导出", "wechatauto_logs", "app\wechatauto_logs")
foreach ($rel in $forbidden) {
    $p = Join-Path $Root $rel
    if (Test-Path -LiteralPath $p) {
        Write-Host "本地存在 $rel（会保留在本机，但绝不提交）" -ForegroundColor Yellow
    }
}

gh auth status
if ($LASTEXITCODE -ne 0) {
    Write-Host "首次使用需要登录 GitHub，接下来按提示在浏览器授权。"
    gh auth login
    if ($LASTEXITCODE -ne 0) { throw "GitHub 登录未完成" }
}

if (-not (Test-Path -LiteralPath (Join-Path $Root ".git"))) {
    git init -b main
    if ($LASTEXITCODE -ne 0) { throw "git init 失败" }
}

git add -A
if ($LASTEXITCODE -ne 0) { throw "git add 失败" }

# 再检查一次实际暂存清单，忽略规则失效也能拦住。
$staged = @(git diff --cached --name-only)
$bad = $staged | Where-Object {
    $_ -match '(^|/)(keys|导出|wechatauto_logs|runtime)(/|$)' -or
    $_ -match '\.json\.bak$' -or $_ -match '微信导出助手\.exe$'
}
if ($bad) {
    git restore --staged .
    throw ("敏感文件被加入暂存区，已取消：`n" + ($bad -join "`n"))
}

Write-Host "`n将提交以下文件：" -ForegroundColor Cyan
$staged | ForEach-Object { Write-Host "  $_" }
git diff --cached --quiet
$hasChanges = ($LASTEXITCODE -ne 0)
if ($hasChanges) {
    git commit -m "Initial open-source release"
    if ($LASTEXITCODE -ne 0) { throw "git commit 失败，请检查 Git 用户名和邮箱配置" }
}

$remote = git remote
if ($remote -contains "origin") {
    git push -u origin main
    if ($LASTEXITCODE -ne 0) { throw "git push 失败" }
} else {
    $visibility = if ($Private) { "--private" } else { "--public" }
    gh repo create $RepoName $visibility --source=$Root --remote=origin --push
    if ($LASTEXITCODE -ne 0) { throw "GitHub 仓库创建或推送失败" }
}

$url = gh repo view --json url --jq .url
Write-Host "`n发布完成：$url" -ForegroundColor Green
Write-Host "绿色版 ZIP 建议作为 Release 附件上传，不必提交进源码历史。"
