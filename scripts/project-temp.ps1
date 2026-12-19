# Keep per-process build and test scratch files inside the ignored build directory.
$cacheRoot = Join-Path (Split-Path -Parent $PSScriptRoot) 'build\release-temp'
$env:TEMP = (New-Item -ItemType Directory -Force -Path $cacheRoot).FullName
$env:TMP = $env:TEMP
$env:TMPDIR = $env:TEMP
$env:PYINSTALLER_CONFIG_DIR = $env:TEMP
$env:npm_config_cache = Join-Path $env:TEMP 'npm'
$env:PIP_CACHE_DIR = Join-Path $env:TEMP 'pip'
