# Windows PowerShell 5.1 compatible; keep this file ASCII-only to avoid encoding issues.
$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

# In PowerShell 7, native stderr from a failed Python launcher can otherwise
# become a terminating ErrorRecord when ErrorActionPreference is Stop.
if (Get-Variable -Name PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue) {
    $PSNativeCommandUseErrorActionPreference = $false
}

function Test-PythonRuntime {
    param([string]$Executable, [string[]]$PrefixArgs = @())
    if ([string]::IsNullOrWhiteSpace($Executable)) { return $false }
    try {
        $output = & $Executable @PrefixArgs -c "import sys; print('%d.%d.%d' % sys.version_info[:3]); raise SystemExit(0 if sys.version_info >= (3,10) else 1)" 2>$null
        $code = $LASTEXITCODE
        if ($code -eq 0) {
            $script:SelectedPython = $Executable
            $script:SelectedPythonArgs = @($PrefixArgs)
            $script:SelectedPythonVersion = ($output | Select-Object -Last 1)
            return $true
        }
    } catch { }
    return $false
}

$script:SelectedPython = $null
$script:SelectedPythonArgs = @()
$script:SelectedPythonVersion = $null

# First try the Python launcher, but do not assume it has an installed runtime.
$PyCommand = Get-Command py.exe -ErrorAction SilentlyContinue
if ($PyCommand) {
    foreach ($Version in @('3.13', '3.12', '3.11', '3.10')) {
        if (Test-PythonRuntime -Executable $PyCommand.Source -PrefixArgs @("-$Version")) { break }
    }
}

# Then try normal PATH entries (python/python3), including installations where
# the py launcher exists but has no registered runtimes.
if (-not $script:SelectedPython) {
    foreach ($Name in @('python.exe', 'python3.exe', 'python', 'python3')) {
        $Command = Get-Command $Name -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($Command -and $Command.Source) {
            if (Test-PythonRuntime -Executable $Command.Source) { break }
        }
    }
}

# Finally inspect common per-user and machine-wide installation locations.
if (-not $script:SelectedPython) {
    $SearchRoots = @()
    if ($env:LOCALAPPDATA) { $SearchRoots += (Join-Path $env:LOCALAPPDATA 'Programs\Python') }
    if ($env:ProgramFiles) { $SearchRoots += $env:ProgramFiles }
    if (${env:ProgramFiles(x86)}) { $SearchRoots += ${env:ProgramFiles(x86)} }
    $SearchRoots += 'C:\Python310', 'C:\Python311', 'C:\Python312', 'C:\Python313'
    foreach ($Root in ($SearchRoots | Select-Object -Unique)) {
        if (-not (Test-Path $Root)) { continue }
        $Candidates = @()
        if ((Split-Path $Root -Leaf) -match '^Python3\d+$' -and (Test-Path (Join-Path $Root 'python.exe'))) {
            $Candidates += (Join-Path $Root 'python.exe')
        } else {
            $PythonFolders = Get-ChildItem -Path $Root -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^Python(3\d+)?$' }
            foreach ($Folder in $PythonFolders) {
                $CandidatePath = Join-Path $Folder.FullName 'python.exe'
                if (Test-Path $CandidatePath) { $Candidates += $CandidatePath }
            }
        }
        foreach ($Candidate in $Candidates) {
            if (Test-PythonRuntime -Executable $Candidate) { break }
        }
        if ($script:SelectedPython) { break }
    }
}

if (-not $script:SelectedPython) {
    Write-Host 'Python 3.10 or newer was not found.' -ForegroundColor Red
    Write-Host 'Install Python from https://www.python.org/downloads/windows/.'
    Write-Host 'During installation, enable the option to add Python to PATH.'
    Write-Host 'Then close and reopen PowerShell and run .\install.ps1 again.'
    exit 1
}

Write-Host ("Using Python {0}" -f $script:SelectedPythonVersion) -ForegroundColor Green
$VenvRoot = Join-Path $ProjectRoot '.venv'
$VenvPython = Join-Path $VenvRoot 'Scripts\python.exe'

# Recover from an interrupted or manually damaged virtual-environment creation.
if ((Test-Path $VenvRoot) -and -not (Test-Path $VenvPython)) {
    Write-Host 'Removing an incomplete virtual environment...' -ForegroundColor Yellow
    Remove-Item -LiteralPath $VenvRoot -Recurse -Force
}

if (-not (Test-Path $VenvPython)) {
    Write-Host 'Creating virtual environment...' -ForegroundColor Cyan
    & $script:SelectedPython @script:SelectedPythonArgs -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the virtual environment.' }
}

Write-Host 'Installing Python dependencies...' -ForegroundColor Cyan
& $VenvPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw 'Could not upgrade pip.' }
& $VenvPython -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Could not install Python dependencies.' }

$LocalFfmpeg = Join-Path $ProjectRoot 'tools\ffmpeg\bin'
if (Test-Path (Join-Path $LocalFfmpeg 'ffmpeg.exe')) {
    $env:PATH = "$LocalFfmpeg;$env:PATH"
}

Write-Host ''
Write-Host 'Python dependencies installed successfully.' -ForegroundColor Green
$Ffmpeg = Get-Command ffmpeg.exe -ErrorAction SilentlyContinue
$Ffprobe = Get-Command ffprobe.exe -ErrorAction SilentlyContinue
if (-not $Ffmpeg -or -not $Ffprobe) {
    Write-Host 'FFmpeg/FFprobe were not found in PATH.' -ForegroundColor Yellow
    Write-Host 'Install them, for example: winget install Gyan.FFmpeg'
    Write-Host 'Then open a new PowerShell window and run: ffmpeg -version'
} else {
    Write-Host 'FFmpeg and FFprobe were found.' -ForegroundColor Green
}
Write-Host 'Next step: .\start.ps1'
