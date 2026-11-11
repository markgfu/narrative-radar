param([int]$Port=8772)
$ErrorActionPreference='Stop'
if($Port -lt 1024 -or $Port -gt 65535){throw '端口须在1024至65535之间。'}
$reviewRoot=Join-Path $PSScriptRoot '.private-social/x-review-20261013-v01'
$corpusRoot=Join-Path $PSScriptRoot '.private-social/unified-development-20261013-v01'
$taskPython=Join-Path $PSScriptRoot '.venv-harness/Scripts/python.exe'
foreach($taskPath in @($taskPython,(Join-Path $reviewRoot 'candidate_queue.sqlite'),(Join-Path $corpusRoot 'documents.jsonl'))){
    if(-not(Test-Path -LiteralPath $taskPath)){throw '多源审核工作台的本机资料或运行环境尚未建立。'}
}
Write-Host "多源审核工作台：http://127.0.0.1:$Port"
Write-Host '7条待审核解释（雪球4、X3），正式建档0。X候选仅依据已采文字，图片与外链完整性未知。'
Write-Host '该入口使用独立档案库。按Ctrl+C停止；不会自动开启定时采集。'
& $taskPython -X utf8 (Join-Path $PSScriptRoot 'narrative_server.py') --port $Port --db (Join-Path $reviewRoot 'candidate_queue.sqlite') --corpus (Join-Path $corpusRoot 'documents.jsonl') --scope (Join-Path $corpusRoot 'scope.json') --index (Join-Path $corpusRoot 'knowledge.sqlite')
