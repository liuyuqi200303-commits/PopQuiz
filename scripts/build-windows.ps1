$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\project-temp.ps1"
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    if (Test-Path -LiteralPath 'dist\PopQuiz\.data') { throw 'Move your portable installation out of dist before rebuilding.' }
    & npm.cmd --prefix frontend run build
    if ($LASTEXITCODE -ne 0) { throw 'Web build failed.' }
    & .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --onedir --windowed --noupx --log-level WARN `
        --name PopQuiz --specpath build --icon "$root\desktop\popquiz.ico" `
        --add-data "$root\desktop\popquiz.ico:desktop" --add-data "$root\frontend\dist:frontend/dist" `
        --hidden-import pystray._win32 --hidden-import win32crypt --hidden-import tiktoken_ext.openai_public `
        --collect-submodules langchain_openai --collect-submodules langgraph.checkpoint.sqlite `
        --copy-metadata langgraph --copy-metadata langchain-core --copy-metadata langchain-openai `
        --copy-metadata langsmith --copy-metadata openai "$root\main.py"
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }

    $compiler = @(
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
        (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
    if (-not $compiler) { throw 'Install Inno Setup 6 or add ISCC.exe to PATH.' }
    & $compiler /Qp scripts\PopQuiz.iss
    if ($LASTEXITCODE -ne 0) { throw 'Installer compilation failed.' }
    Compress-Archive -LiteralPath 'dist\PopQuiz' -DestinationPath 'dist\PopQuiz-Portable.zip' -Force
} finally {
    Pop-Location
}
