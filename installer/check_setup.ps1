# check_setup.ps1 - plays a new user with the finished Mochi-Setup.exe: install, start, talk to Mochi,
# update while it runs, remove. It takes over the Mochi of the PC it runs on, so it only runs on
# GitHub's throw-away machines (.github\workflows\installer.yml).

param([string]$Setup = (Join-Path $PSScriptRoot '..\dist\Mochi-Setup.exe'))
$ErrorActionPreference = 'Stop'
if (-not $env:GITHUB_ACTIONS) { throw 'This would replace and then remove the Mochi on this PC. It only runs on GitHub.' }

$app = Join-Path $env:LOCALAPPDATA 'Programs\Mochi'
$exe = Join-Path $app 'Mochi.exe'
$data = Join-Path $env:APPDATA 'Mochi'
$desktop = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Mochi.lnk'
$menu = Join-Path ([Environment]::GetFolderPath('Programs')) 'Mochi.lnk'
$hosts = Join-Path $env:SystemRoot 'System32\drivers\etc\hosts'
$temp = Join-Path $env:RUNNER_TEMP 'mochi-check'
New-Item -ItemType Directory -Force $temp | Out-Null
$script:bad = 0

function Check([string]$what, $ok, [string]$more = '') {
    if ($ok) { Write-Host "ok    $what  $more" } else { $script:bad++; Write-Host "::error::$what  $more" }
}
function Run([string]$file, [string]$arguments, [int]$seconds = 120) {
    $p = Start-Process $file $arguments -PassThru
    $null = $p.Handle
    if (-not $p.WaitForExit($seconds * 1000)) { $p.Kill(); return 'too slow' }
    return $p.ExitCode
}
function Wait-For([scriptblock]$what, [int]$seconds = 60) {
    $end = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $end) { if (& $what) { return $true }; Start-Sleep -Milliseconds 500 }
    return $false
}
function Read-Log([string]$name) {
    $f = Join-Path $data "logs\$name"
    if (Test-Path $f) { Get-Content $f -Encoding UTF8 } else { @() }
}
function Get-Startup { (Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -ErrorAction SilentlyContinue).Mochi }
function Get-Mochi { @(Get-Process -Name Mochi -ErrorAction SilentlyContinue) }
function Install([string]$tasks, [string]$log) {
    Run $Setup "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART $tasks /LOG=`"$temp\$log`"" 600
}
function Remove-Mochi {
    $code = Run (Join-Path $app 'unins000.exe') "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG=`"$temp\remove.log`""
    $null = Wait-For { -not (Test-Path $app) } 40        # it finishes from a copy of itself
    return $code
}

Write-Host "`n--- 1. install, with voice"
$code = Install '/TASKS="desktopicon,voice"' 'install.log'
Check 'Setup finishes' ($code -eq 0) "code $code"
Check 'Mochi is there' (Test-Path $exe)
Check 'in the Start menu and on the desktop' ((Test-Path $menu) -and (Test-Path $desktop))
$model = Join-Path $app 'speech-model\model.bin'
Check 'the voice part was downloaded' ((Test-Path $model) -and (Get-Item $model).Length -eq 483545366)

Write-Host "`n--- 2. start it from the Start menu"
Start-Process $menu
Check 'the island appears' (Wait-For { (Read-Log 'mochi.log') -match 'Island shown' } 90)
Start-Sleep 12
Check 'it keeps running' ((Get-Mochi).Count -ge 2) "$((Get-Mochi).Count) processes"
Check 'it starts with Windows' ((Get-Startup) -eq "`"$exe`" --startup") "$(Get-Startup)"
$errors = @((Read-Log 'mochi.log') -match '\[(ERROR|CRITICAL)\]')
Check 'nothing went wrong inside' ($errors.Count -eq 0) ($errors | Select-Object -First 3 | Out-String)

Write-Host "`n--- 3. talk to it"
Add-Type -AssemblyName System.Speech
$wav = Join-Path $temp 'say.wav'
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voice.SetOutputToWaveFile($wav, (New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, 'Sixteen', 'Mono')))
$voice.Speak('Set a timer for ten minutes.')
$voice.Dispose()
$null = Run $exe "--check-voice `"$wav`"" 180
$heard = (Read-Log 'voice-check.log') -match 'recognised'
Check 'it understands a sentence' ("$heard" -match 'timer') "$heard"

Write-Host "`n--- 4. update while it runs"
$code = Install '' 'update.log'
Check 'the update finishes' ($code -eq 0) "code $code"
Check 'the running Mochi closed properly' ((Read-Log 'mochi.log') -match 'Quitting')
Check 'the voice part is kept, not downloaded again' ((Test-Path $model) -and -not (Select-String -Path "$temp\update.log" -Pattern 'huggingface' -Quiet))
Check 'settings are kept' (Test-Path (Join-Path $data 'settings.json'))

Write-Host "`n--- 5. remove it while focus mode blocks a site (Mochi isn't started first: it would unblock it by itself)"
$before = [IO.File]::ReadAllText($hosts)
$null = Run $exe '--hosts-helper apply youtube.com'
Check 'the site is blocked' ([IO.File]::ReadAllText($hosts) -match 'MOCHI FOCUS BLOCK')
$code = Remove-Mochi
Check 'the uninstaller finishes' ($code -eq 0) "code $code"
Check 'the site works again' ([IO.File]::ReadAllText($hosts).Trim() -eq $before.Trim())
Check 'no program files are left' (-not (Test-Path $app)) "$(if (Test-Path $app) { (Get-ChildItem $app -Recurse -Name | Select-Object -First 5) -join ', ' })"
Check 'no shortcuts and no startup entry are left' (-not (Test-Path $menu) -and -not (Test-Path $desktop) -and -not (Get-Startup))
Check 'your data stays unless you say otherwise' (Test-Path (Join-Path $data 'settings.json'))

Write-Host "`n--- 6. without voice, and forgetting everything"
$code = Install '/TASKS=""' 'small.log'
Check 'Setup finishes' ($code -eq 0) "code $code"
Check 'nothing extra: no voice part, no desktop icon' (-not (Test-Path (Join-Path $app 'speech-model')) -and -not (Test-Path $desktop))
Start-Process $menu
$null = Wait-For { (Get-Mochi).Count -ge 2 } 30
Start-Sleep 8
$code = Run $exe '--forget-me'
Check 'Mochi closes and forgets everything' ($code -eq 0 -and -not (Test-Path $data) -and (Get-Mochi).Count -eq 0) "code $code"
Start-Process $menu
$null = Wait-For { (Get-Mochi).Count -ge 2 } 30
Start-Sleep 8
$code = Remove-Mochi
Check 'a running Mochi closes and is removed' ($code -eq 0 -and -not (Test-Path $app) -and (Get-Mochi).Count -eq 0) "code $code"

if ($script:bad) { throw "$($script:bad) checks failed" }
Write-Host "`nAll good: Mochi Setup works for a new user."
