# check_install.ps1 - shows whether the installed Mochi is running, its shortcuts and startup entry.
$procs = Get-Process -Name Mochi -ErrorAction SilentlyContinue
"Running Mochi processes : $($procs.Count)"
$procs | ForEach-Object { "  pid $($_.Id)  $($_.Path)" }
"Desktop shortcut        : $(Test-Path (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Mochi.lnk'))"
"Start menu shortcut     : $(Test-Path (Join-Path ([Environment]::GetFolderPath('Programs')) 'Mochi.lnk'))"
"Startup entry           : $((Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name Mochi -ErrorAction SilentlyContinue).Mochi)"
$ports = foreach ($p in $procs) { Get-NetTCPConnection -State Listen -OwningProcess $p.Id -ErrorAction SilentlyContinue }
"Local server ports      : $(if ($ports) { ($ports | ForEach-Object { $_.LocalPort }) -join ', ' } else { 'none' })"
