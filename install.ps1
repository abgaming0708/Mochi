# install.ps1 - installs Mochi for the current user (no admin needed).
#
#   1. copies the built app (dist\Mochi) to %LOCALAPPDATA%\Programs\Mochi
#   2. adds Mochi to the Start menu and the Desktop
#   3. starts it (Mochi then registers itself to launch at sign-in; toggle in Settings)
#
# Run after building:   powershell -ExecutionPolicy Bypass -File .\install.ps1
# Re-run it after every rebuild to update the installed copy.

param([switch]$NoDesktopShortcut)
$ErrorActionPreference = 'Stop'

$src = Join-Path $PSScriptRoot 'dist\Mochi'
if (-not (Test-Path (Join-Path $src 'Mochi.exe'))) {
    throw "No build found. Build first: .\.venv\Scripts\pyinstaller.exe mochi.spec --noconfirm --clean"
}
$dest = Join-Path $env:LOCALAPPDATA 'Programs\Mochi'

# Close a running Mochi so its files can be replaced.
Get-Process -Name Mochi -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Milliseconds 800

New-Item -ItemType Directory -Force -Path $dest | Out-Null
robocopy $src $dest /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "Copying failed (robocopy code $LASTEXITCODE)" }

$exe = Join-Path $dest 'Mochi.exe'
$shell = New-Object -ComObject WScript.Shell
function New-MochiShortcut([string]$path) {
    $s = $shell.CreateShortcut($path)
    $s.TargetPath = $exe
    $s.WorkingDirectory = $dest
    $s.IconLocation = "$exe,0"
    $s.Description = 'Mochi - your cute desktop companion'
    $s.Save()
}
New-MochiShortcut (Join-Path ([Environment]::GetFolderPath('Programs')) 'Mochi.lnk')
if (-not $NoDesktopShortcut) {
    New-MochiShortcut (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Mochi.lnk')
}

Start-Process -FilePath $exe -WorkingDirectory $dest
Write-Host "Mochi installed to $dest and started. Find it in the Start menu or on your Desktop."
