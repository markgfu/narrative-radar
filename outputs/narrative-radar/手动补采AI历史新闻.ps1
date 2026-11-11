$ErrorActionPreference = 'Stop'
$taskRoot = $PSScriptRoot
$taskPython = Join-Path $taskRoot '.venv-harness/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) { throw '缺少项目Python环境，请先检查工作台配置。' }
Push-Location -LiteralPath $taskRoot
try { & $taskPython 'ai_labor_history_cli.py' --collect; if ($LASTEXITCODE -ne 0) { throw '历史补采未完成，原始回执已保留，请勿反复重采。' } }
finally { Pop-Location }
