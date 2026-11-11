param([switch]$Preview, [string]$Date, [switch]$OffTarget)
$ErrorActionPreference = 'Stop'
$taskPython = Join-Path $PSScriptRoot '.venv-data/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) { throw '缺少项目数据运行环境 .venv-data。' }
if (-not $Date) { $Date = [DateTimeOffset]::UtcNow.ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd') }
$taskOperation = if ($Preview) { 'preview' } else { 'run' }
$taskArgs = @('-X', 'utf8', 'ai_labor_daily_cli.py', $taskOperation, '--date', $Date)
if ($OffTarget) { $taskArgs += '--off-target' }
Push-Location -LiteralPath $PSScriptRoot
try {
    $taskLines = & $taskPython @taskArgs
    if ($LASTEXITCODE -ne 0) { throw '日级快照未正常结束；已保存的候选和失败仍保留，请查看批次日志。' }
    $taskResult = ($taskLines -join [Environment]::NewLine) | ConvertFrom-Json
    if ($Preview) {
        Write-Output ('目标日期：' + $Date + '；北京时间21:00–21:30手动开始。')
        Write-Output '固定检索人工智能、就业、招聘、岗位各两页，每页10条；保留所有媒体标签、候选和失败。'
        Write-Output '最多8次搜索、80个正文文档、含跳转共248次请求。本次只查看计划，外部请求为0。'
    } elseif ($taskResult.status -eq 'timing_not_in_window') {
        Write-Output '当前不在目标日期21:00–21:30开始窗口，本次未采集；可在窗口内手动运行。'
    } else {
        Write-Output ('批次：' + $taskResult.run_id + '；状态：' + $taskResult.status)
        if ($taskResult.same_day_receipt_reused) { Write-Output '同日期同类别已有尝试，返回原回执，没有重新采集。' }
        if ($OffTarget) { Write-Output '本次属于独立诊断槽，不作为正式日级点。' }
        Write-Output ('取得正文：' + $taskResult.counts.body_captured + '；摘要：' + $taskResult.public_summary_path)
        Write-Output '这是固定检索前缀的文字样本；仍需独立复核正文、时间、身份和分母，尚未发布叙事指标。'
    }
} finally { Pop-Location }
