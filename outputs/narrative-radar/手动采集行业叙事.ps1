param([switch]$Refresh)
$ErrorActionPreference='Stop'
& (Join-Path $PSScriptRoot '手动采集今日资料.ps1') -Discovery -Refresh:$Refresh
