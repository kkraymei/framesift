param([Parameter(ValueFromRemainingArguments = $true)][string[]]$AppArguments)
$ErrorActionPreference = 'Stop'
$frameshiftRoot = Split-Path -Parent $PSScriptRoot
$frameshiftCandidates = @(
    (Join-Path $frameshiftRoot '.runtime\python\python.exe'),
    (Join-Path $frameshiftRoot '.venv\Scripts\python.exe')
)
$frameshiftPython = $frameshiftCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $frameshiftPython) {
    $frameshiftPython = (Get-Command python -ErrorAction Stop).Source
}
$frameshiftPreviousPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = (Join-Path $frameshiftRoot 'src') + [IO.Path]::PathSeparator + $frameshiftPreviousPath
    & $frameshiftPython -m frameshift @AppArguments
    if ($LASTEXITCODE -ne 0) { throw "FrameShift exited with code $LASTEXITCODE" }
}
finally {
    if ($null -eq $frameshiftPreviousPath) { Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue }
    else { $env:PYTHONPATH = $frameshiftPreviousPath }
}
