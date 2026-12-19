# Windows PowerShell 5.1 compatible; keep this file ASCII-only to avoid encoding issues.
$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot
$VenvPython = Join-Path $ProjectRoot '.venv\Scripts\python.exe'

if (-not (Test-Path $VenvPython)) {
    Write-Host 'Virtual environment not found. Run .\install.ps1 first.' -ForegroundColor Red
    exit 1
}

if (Get-Variable -Name PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue) {
    $PSNativeCommandUseErrorActionPreference = $false
}
$VersionCheck = & $VenvPython -c "import sys; print('%d.%d' % sys.version_info[:2]); raise SystemExit(0 if sys.version_info >= (3,10) else 1)" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host 'The virtual environment uses Python older than 3.10 or is damaged. Run .\install.ps1 again.' -ForegroundColor Red
    exit 1
}

$LocalFfmpeg = Join-Path $ProjectRoot 'tools\ffmpeg\bin'
if (Test-Path (Join-Path $LocalFfmpeg 'ffmpeg.exe')) {
    $env:PATH = "$LocalFfmpeg;$env:PATH"
}

$Ffmpeg = Get-Command ffmpeg.exe -ErrorAction SilentlyContinue
$Ffprobe = Get-Command ffprobe.exe -ErrorAction SilentlyContinue
if (-not $Ffmpeg -or -not $Ffprobe) {
    Write-Host 'FFmpeg/FFprobe were not found. Install them (for example: winget install Gyan.FFmpeg), add their bin folder to PATH, then reopen PowerShell.' -ForegroundColor Red
    exit 1
}

& $VenvPython 'scripts\self_check.py'
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Environment check failed. Review the messages above.' -ForegroundColor Red
    exit 1
}

$Port = if ($env:FRAMEWORKBENCH_PORT) { $env:FRAMEWORKBENCH_PORT } elseif ($env:VIDEOPLAYER_PORT) { $env:VIDEOPLAYER_PORT } else { '5000' }
Write-Host ''
Write-Host "Starting FrameWorkbench: http://127.0.0.1:$Port" -ForegroundColor Green
Write-Host 'Press Ctrl+C to stop. The server is available only on this computer.'
& $VenvPython 'app.py'
exit $LASTEXITCODE
