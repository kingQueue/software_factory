$ErrorActionPreference = 'Stop'
$factoryPython = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python310\python.exe'
if (Test-Path -LiteralPath $factoryPython) {
    & $factoryPython (Join-Path $PSScriptRoot 'factory.py') @args
} else {
    & python (Join-Path $PSScriptRoot 'factory.py') @args
}
exit $LASTEXITCODE

