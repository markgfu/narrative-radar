param([int]$Port=8773)
$ErrorActionPreference='Stop'
if($Port -lt 1024 -or $Port -gt 65535){throw '端口须在1024至65535之间。'}
$taskPython=Join-Path $PSScriptRoot '.venv-harness/Scripts/python.exe'
if(-not(Test-Path -LiteralPath $taskPython)){throw '项目运行环境尚未安装。'}
Write-Host "叙事雷达：http://127.0.0.1:$Port"
Write-Host '统一研究、档案、证据与订阅入口。按Ctrl+C停止。新增自选ETF触发一次资料初始化；后续采集手动运行。'
& $taskPython -X utf8 (Join-Path $PSScriptRoot 'radar_server.py') --port $Port
