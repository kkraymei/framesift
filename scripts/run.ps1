param([Parameter(ValueFromRemainingArguments = $true)][string[]]$AppArguments)
$ErrorActionPreference = 'Stop'
$framesiftRoot = Split-Path -Parent $PSScriptRoot
$framesiftCandidates = @(
    (Join-Path $framesiftRoot '.runtime\python\python.exe'),
    (Join-Path $framesiftRoot '.venv\Scripts\python.exe')
)
$framesiftPython = $framesiftCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $framesiftPython) {
    $framesiftPython = (Get-Command python -ErrorAction Stop).Source
}
$framesiftPreviousPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = (Join-Path $framesiftRoot 'src') + [IO.Path]::PathSeparator + $framesiftPreviousPath
    & $framesiftPython -m framesift @AppArguments
    if ($LASTEXITCODE -ne 0) { throw "FrameSift exited with code $LASTEXITCODE" }
}
finally {
    if ($null -eq $framesiftPreviousPath) { Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue }
    else { $env:PYTHONPATH = $framesiftPreviousPath }
}
