# Tests the source, builds the EXE and packs release\RCM-Setup-<version>.zip. Installs nothing.
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
param([string]$Python = '')
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$src = Join-Path $here 'src'
$work = Join-Path $here 'build'

# The official LibreHardwareMonitor download, pinned by its SHA-256.
$lhmUrl = 'https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v0.9.6/LibreHardwareMonitor.zip'
$lhmSha = '086D9F1B5A99E643EDC2CFAAAC16051685B551E4C5AC0B32A57C58C0E529C001'

function Invoke-Native([string]$what, [string]$exe, [string[]]$arguments) {
    Write-Host "==> $what" -ForegroundColor Cyan
    $ErrorActionPreference = 'Continue'   # pip and PyInstaller report progress on stderr
    & $exe @arguments | Out-Host
    $code = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($code -ne 0) { throw "Failed: $what (exit code $code)" }
}

function Assert-Python([string]$exe) {
    $check = & $exe -c "import sys; print('%d.%d %d' % (*sys.version_info[:2], sys.maxsize > 2**32))"
    if ($check -ne '3.12 1') { throw "Python 3.12 64-bit is required, this is $check ($exe)" }
}

$venv = Join-Path $here '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $venv)) {
    if (-not $Python) {
        $found = @((Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
                   (Join-Path $env:ProgramFiles 'Python312\python.exe')) | Where-Object { Test-Path -LiteralPath $_ }
        if ($found) { $Python = @($found)[0] }
    }
    if (-not $Python) { throw 'Python 3.12 (64-bit) was not found. Pass its python.exe with -Python.' }
    Assert-Python $Python
    Invoke-Native 'Creating .venv' $Python @('-m', 'venv', (Join-Path $here '.venv'))
}
Assert-Python $venv
Invoke-Native 'Installing the pinned packages' $venv @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', '-r', (Join-Path $here 'requirements.txt'))

New-Item -ItemType Directory -Force -Path $work | Out-Null
$zip = Join-Path $work 'LibreHardwareMonitor-0.9.6.zip'
if (-not (Test-Path -LiteralPath $zip)) {
    Write-Host '==> Downloading LibreHardwareMonitor 0.9.6' -ForegroundColor Cyan
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -UseBasicParsing -Uri $lhmUrl -OutFile $zip
}
if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $lhmSha) { throw "Unexpected SHA-256: $zip. Delete it and try again." }
$env:RCM_LHM_DIR = Join-Path $work 'lhm'
Expand-Archive -LiteralPath $zip -DestinationPath $env:RCM_LHM_DIR -Force

Invoke-Native 'Writing version resources' $venv @((Join-Path $src 'generate_release_metadata.py'))
Invoke-Native 'Running the tests' $venv @((Join-Path $here 'tests\run_tests.py'))
Push-Location $src
try {
    Invoke-Native 'Building the EXE (1 to 3 minutes)' $venv @('-m', 'PyInstaller', '--noconfirm', '--log-level', 'WARN',
        '--workpath', (Join-Path $work 'pyinstaller'), '--distpath', (Join-Path $here 'dist'), 'RayClusterManager.spec')
} finally { Pop-Location }
$exe = Join-Path $here 'dist\RayClusterManager.exe'
Invoke-Native 'Trying the EXE in a temporary profile' $venv @((Join-Path $here 'tests\smoke_test.py'), $exe)
Invoke-Native 'Packing the ZIP' $venv @((Join-Path $here 'tests\pack.py'), $exe)
