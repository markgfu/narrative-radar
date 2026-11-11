$ErrorActionPreference='Stop'
$werssProject=$PSScriptRoot
$werssPython=Join-Path $werssProject '.venv-werss/Scripts/python.exe'
$werssLauncher=Join-Path $werssProject '.private-werss/launcher.py'
if (-not (Test-Path -LiteralPath $werssPython) -or -not (Test-Path -LiteralPath $werssLauncher)) {
    throw '本机公众号服务尚未准备完成，请先查看部署检查结果。'
}
& $werssPython $werssLauncher
exit $LASTEXITCODE
