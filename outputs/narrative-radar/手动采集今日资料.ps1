param([switch]$Refresh,[switch]$Discovery)
$ErrorActionPreference='Stop'
$taskPython=Join-Path $PSScriptRoot '.venv-harness/Scripts/python.exe'
if(-not(Test-Path -LiteralPath $taskPython)){throw '项目运行环境尚未建立。'}
Write-Host '手动采集：固定新闻、雪球、X与两只ETF行情。原文保存在本机私有目录。'
Write-Host '同一天默认复用已采结果；没有定时任务或模型调用。'
$taskArgs=@('-X','utf8',(Join-Path $PSScriptRoot 'collection_cli.py'))
if($Discovery){
    Write-Host '使用独立v2来源版本：行业解释发现不要求出现ETF，相关性和传播程度待复核。'
    $taskArgs+=@('--panel',(Join-Path $PSScriptRoot 'config/collection_panel_v02.json'))
}
$taskArgs+='collect'
if($Refresh){$taskArgs+='--refresh'}
& $taskPython @taskArgs
