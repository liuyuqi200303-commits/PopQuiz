$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\project-temp.ps1"
Push-Location (Join-Path $PSScriptRoot '..\frontend')
try {
    npm.cmd ci --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw "npm ci failed ($LASTEXITCODE)" }
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw "Web build failed ($LASTEXITCODE)" }
}
finally {
    Pop-Location
}
