param([switch]$Blank, [int]$Port = 8770)
$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv-harness/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) { throw '项目的 Harness 运行环境尚未安装。' }
$catalogPath = Join-Path $projectRoot 'data/narratives/catalog.sqlite'
if (-not $Blank) {
    $demoConfig = Get-Content -LiteralPath (Join-Path $projectRoot 'config/narrative_demo.json') -Raw -Encoding utf8 | ConvertFrom-Json
    $catalogPath = Join-Path $projectRoot $demoConfig.database
}
Write-Host "叙事工作台：http://127.0.0.1:$Port"
Write-Host '打开以上地址即可使用。按 Ctrl+C 停止；默认载入真实历史新闻演示，-Blank 打开空白档案库。'
& $pythonPath -X utf8 (Join-Path $projectRoot 'narrative_server.py') --db $catalogPath --port $Port
