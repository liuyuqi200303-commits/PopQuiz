$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\pythonw.exe'
$entry = Join-Path $project 'main.py'
$icon = Join-Path $project 'desktop\popquiz.ico'
foreach ($file in @($python, $entry, $icon)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "Missing PopQuiz file: $file"
    }
}

$programs = (New-Item -ItemType Directory -Force -Path (Join-Path $project '.data')).FullName
$path = Join-Path $programs 'PopQuiz.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($path)
if ((Test-Path -LiteralPath $path) -and $shortcut.Description -ne 'PopQuiz desktop practice') {
    throw "Another shortcut already exists: $path"
}
$shortcut.TargetPath = $python
$shortcut.Arguments = '-B "' + $entry + '"'
$shortcut.WorkingDirectory = $project
$shortcut.IconLocation = "$icon,0"
$shortcut.Description = 'PopQuiz desktop practice'
$shortcut.Save()
Write-Output $path
