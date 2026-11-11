param([switch]$Preview)
$ErrorActionPreference = 'Stop'
$taskPython = Join-Path $PSScriptRoot '.venv-data/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) { throw '缺少项目数据运行环境 .venv-data。' }
Push-Location -LiteralPath $PSScriptRoot
try {
    $taskOperation = if ($Preview) { 'preview' } else { 'run' }
    $taskLines = & $taskPython -X utf8 'ai_labor_expanded_cli.py' $taskOperation
    if ($LASTEXITCODE -ne 0) { throw '扩展采集未正常结束。已保存的候选和失败记录保留，请先查看本批日志。' }
    $taskResult = ($taskLines -join [Environment]::NewLine) | ConvertFrom-Json
    if ($Preview) {
        Write-Output '扩展清单 v0.2：观察池按人工智能、就业、招聘、岗位各取两页；专题池按替代、裁员、岗位变化等六组查询各取一页。'
        Write-Output '不再按四报标签排除新闻；专题池单独保存，不混入观察池分母。最多14次检索、140次正文请求。'
        Write-Output '本次只查看计划，没有请求外部数据。'
    } else {
        Write-Output ('扩展采集批次：' + $taskResult.run_id)
        Write-Output '完整候选、原文与时间保存在该批次中；是否构成叙事及分母仍需独立复核。'
        Write-Output ('采集摘要：' + $taskResult.public_summary_path)
    }
    if ($Preview) {
        $taskCorrectionLines = & $taskPython -X utf8 'ai_labor_discovery_cli.py' 'preview'
    } else {
        $taskCorrectionLines = & $taskPython -X utf8 'ai_labor_discovery_cli.py' 'run' '--parent-run-id' $taskResult.run_id
    }
    if ($LASTEXITCODE -ne 0) { throw '裁员/失业定性补采未正常结束。前一批仍然保留，请查看日志。' }
    $taskCorrection = ($taskCorrectionLines -join [Environment]::NewLine) | ConvertFrom-Json
    if ($Preview) {
        Write-Output '定性补充清单 v0.2.1：裁员、失业各取一页，最多2次检索和20次正文；这批不进入观察分母。'
    } else {
        Write-Output ('裁员/失业补充批次：' + $taskCorrection.run_id + '；已取文字：' + $taskCorrection.counts.body_captured)
        Write-Output ('补充摘要：' + $taskCorrection.public_summary_path)
    }
} finally {
    Pop-Location
}
