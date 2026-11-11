param([int]$Port = 8771)
$ErrorActionPreference = 'Stop'
$subscriptionProjectRoot = $PSScriptRoot
$subscriptionPythonPath = Join-Path $subscriptionProjectRoot '.venv-harness/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $subscriptionPythonPath)) { throw '项目运行环境尚未安装。' }
Write-Host "我的订阅：http://127.0.0.1:$Port"
Write-Host '打开以上地址添加RSS信源、手动读取更新、生成日报或周报。按Ctrl+C停止。'
& $subscriptionPythonPath -X utf8 (Join-Path $subscriptionProjectRoot 'subscriptions_server.py') --port $Port
