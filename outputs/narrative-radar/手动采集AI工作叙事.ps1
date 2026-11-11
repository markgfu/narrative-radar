param([switch]$Preview, [switch]$SkipX)
$ErrorActionPreference = 'Stop'
$newsPython = Join-Path $PSScriptRoot '.venv-data/Scripts/python.exe'
$socialPython = Join-Path $PSScriptRoot '.venv-x/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $newsPython)) { throw '缺少项目数据运行环境 .venv-data。' }
if (-not $SkipX -and -not (Test-Path -LiteralPath $socialPython)) { throw '缺少项目 X 运行环境 .venv-x；可用 -SkipX 仅采新闻。' }
Push-Location -LiteralPath $PSScriptRoot
try {
    $operation = if ($Preview) { 'preview' } else { 'run' }
    $newsLines = & $newsPython -X utf8 'ai_labor_cli.py' $operation
    if ($LASTEXITCODE -ne 0) { throw '新闻采集未正常结束。原始批次和失败记录保留，请先查看日志。' }
    $newsResult = ($newsLines -join [Environment]::NewLine) | ConvertFrom-Json
    if ($Preview) {
        Write-Output '新闻预览：人工智能、就业；各按时间取两页，每页10条；保留全部候选，最多40次正文请求。'
        if ($newsResult.refusal_hold_present) { Write-Output '存在此前拒绝记录，正式运行将保留阻断状态。' }
    } else {
        Write-Output ('新闻批次：' + $newsResult.run_id)
        Write-Output ('保留候选行：' + $newsResult.counts.all_returned_rows + '；已取正文：' + $newsResult.counts.body_captured + '。正文与分母待复核。')
        Write-Output ('采集摘要：' + $newsResult.public_summary_path)
    }
    if (-not $SkipX) {
        if ($Preview) {
            $socialLines = & $socialPython -X utf8 -m backend.collection.ai_labor_x_probe preview
        } else {
            $socialLines = & $socialPython -X utf8 -m backend.collection.ai_labor_x_probe run --parent-run-id $newsResult.run_id
        }
        if ($LASTEXITCODE -ne 0) { throw 'X 采集未正常结束。新闻批次仍保留，请先查看各自日志。' }
        $socialResult = ($socialLines -join [Environment]::NewLine) | ConvertFrom-Json
        if ($Preview) {
            Write-Output 'X 预览：两组中立查询，各读取一次最新结果、请求10条主帖，不追加作者或翻页。'
            Write-Output '本次仅核对计划，没有采集数据。'
        } else {
            Write-Output ('X 批次：' + $socialResult.run_id + '；状态：' + $socialResult.status)
            Write-Output ('保留主帖候选：' + $socialResult.candidate_receipt_count + '；元数据：' + $socialResult.public_metadata)
        }
    }
} finally {
    Pop-Location
}
