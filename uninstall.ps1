# uninstall.ps1 - removes Mochi: stops it, removes the startup entry, shortcuts and program folder.
# Your settings/logs in %APPDATA%\Mochi are kept unless you pass -RemoveData.
#
#   powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 [-RemoveData]

param([switch]$RemoveData)

Get-Process -Name Mochi -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Milliseconds 800

Remove-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name 'Mochi' -ErrorAction SilentlyContinue
Remove-Item (Join-Path ([Environment]::GetFolderPath('Programs')) 'Mochi.lnk') -ErrorAction SilentlyContinue
Remove-Item (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Mochi.lnk') -ErrorAction SilentlyContinue
Remove-Item (Join-Path $env:LOCALAPPDATA 'Programs\Mochi') -Recurse -Force -ErrorAction SilentlyContinue
if ($RemoveData) { Remove-Item (Join-Path $env:APPDATA 'Mochi') -Recurse -Force -ErrorAction SilentlyContinue }

Write-Host 'Mochi uninstalled.'
