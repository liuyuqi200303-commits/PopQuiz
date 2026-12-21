[CmdletBinding()]
param([switch]$Docker)

$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\project-temp.ps1"
$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\python.exe'

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Create .venv and install requirements-dev.txt before running this script.'
}

Push-Location -LiteralPath $project
try {
    Write-Host 'Python lint'
    & $python -m ruff check backend desktop evals main.py
    if ($LASTEXITCODE -ne 0) { throw 'Python lint failed.' }

    Write-Host 'Offline evaluation baseline'
    & $python -X utf8 -m unittest evals.test_evaluation evals.test_routing evals.test_adaptive evals.test_adaptive_live
    if ($LASTEXITCODE -ne 0) { throw 'Offline evaluation checks failed.' }

    Write-Host 'TypeScript type check and production build'
    & npm.cmd --prefix frontend run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }

    Write-Host 'Frontend metrics tests'
    & node --experimental-strip-types --test frontend/tests/runMetrics.test.mjs frontend/tests/profile.test.mjs
    if ($LASTEXITCODE -ne 0) { throw 'Frontend metrics tests failed.' }

    Write-Host 'Offline regression tests'
    & $python -u -m desktop.tests.smoke
    if ($LASTEXITCODE -ne 0) { throw 'Offline regression tests failed.' }

    if ($Docker) {
        Write-Host 'Docker desktop integration tests'
        & $python -X utf8 -u -m desktop.tests.docker_e2e
        if ($LASTEXITCODE -ne 0) { throw 'Docker integration tests failed.' }
    }
} finally {
    Pop-Location
}
