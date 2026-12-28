# Build the Windows desktop app.
#
# Default (local use): build into a staging folder, then lay the result out flat as
# dist/frameshift.exe beside dist/_internal and dist/QUICKSTART.txt. An existing build in dist
# is moved, never deleted, into 待清理/ and recorded in 待清理/清单.md for the user to review.
#
# -Folder (release/CI): keep PyInstaller's dist/frameshift/ directory, which is what the
# release workflow smoke-tests and zips.
param(
    [switch]$Folder
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot

function Move-ToCleanup {
    param([string]$Root, [string[]]$Items, [string]$Description)

    $existing = @($Items | Where-Object { Test-Path -LiteralPath $_ })
    if ($existing.Count -eq 0) {
        return
    }
    $cleanup = Join-Path $Root '待清理'
    New-Item -ItemType Directory -Path $cleanup -Force | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $name = "旧版dist-$stamp"
    $archive = Join-Path $cleanup $name
    New-Item -ItemType Directory -Path $archive | Out-Null
    foreach ($item in $existing) {
        Move-Item -LiteralPath $item -Destination $archive
    }
    $list = Join-Path $cleanup '清单.md'
    if (-not (Test-Path -LiteralPath $list)) {
        Set-Content -LiteralPath $list -Encoding utf8 -Value @(
            '# 待清理清单', '', '由用户审核后自行删除。', '',
            '| 名称 | 来源 | 移入原因 | 日期 |', '|---|---|---|---|'
        )
    }
    $date = Get-Date -Format 'yyyy-MM-dd'
    Add-Content -LiteralPath $list -Encoding utf8 -Value "| $name | $Description | 已被 scripts/build.ps1 的新构建替换，保留作回退 | $date |"
    Write-Host "Previous build moved to $archive"
}

function Install-FlatBuild {
    param([string]$Root, [string]$Staged)

    $dist = Join-Path $Root 'dist'
    New-Item -ItemType Directory -Path $dist -Force | Out-Null
    $names = @(Get-ChildItem -LiteralPath $Staged -Force | ForEach-Object { $_.Name })
    # The flat layout's own files, plus a leftover dist/frameshift directory from the folder layout.
    $previous = @($names + 'frameshift' | Select-Object -Unique | ForEach-Object { Join-Path $dist $_ })
    Move-ToCleanup -Root $Root -Items $previous -Description '`dist` 中的上一版构建'
    foreach ($name in $names) {
        Move-Item -LiteralPath (Join-Path $Staged $name) -Destination $dist
    }
    Remove-Item -LiteralPath $Staged
}

Push-Location -LiteralPath $projectRoot
try {
    python -m pip install '.[raw,heif,build]'
    if ($LASTEXITCODE -ne 0) {
        throw 'Dependency installation failed.'
    }

    $distPath = if ($Folder) { 'dist' } else { 'build/flat-dist' }
    if (-not $Folder -and (Test-Path -LiteralPath $distPath)) {
        Remove-Item -LiteralPath $distPath -Recurse -Force  # staging output of an earlier run
    }
    # Not the pyinstaller launcher: it stops working once the project folder has been moved.
    python -m PyInstaller --clean --noconfirm --distpath $distPath frameshift.spec
    if ($LASTEXITCODE -ne 0) {
        throw 'PyInstaller build failed.'
    }

    # PyInstaller places data files in _internal. Keep a copy beside the executable so
    # the first thing a user opens is visible without hunting inside the runtime folder.
    $distribution = Join-Path $projectRoot "$distPath/frameshift"
    Copy-Item -LiteralPath (Join-Path $projectRoot 'QUICKSTART.txt') -Destination $distribution -Force

    if ($Folder) {
        Write-Host 'Build complete. Distribute the entire dist/frameshift directory.'
    }
    else {
        Install-FlatBuild -Root $projectRoot -Staged $distribution
        Write-Host 'Build complete: dist/frameshift.exe (keep dist/_internal beside it).'
    }
}
finally {
    Pop-Location
}
