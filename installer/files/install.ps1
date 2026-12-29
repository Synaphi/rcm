# Installs or updates RCM. Double-click Install.cmd to run it. Running it again is safe.
#   -CheckOnly   only checks whether this PC can take it; changes nothing
[CmdletBinding()]
param([string]$ForProfile = '', [switch]$CheckOnly)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'RayClusterManager.exe'
$expected = ''                                    # read from RayClusterManager.exe.sha256
$folder = 'C:\Program Files\RayClusterManager'    # fixed in src\app_paths.py too
$target = Join-Path $folder 'RayClusterManager.exe'
$previous = Join-Path $folder 'RayClusterManager.previous.exe'
$replaced = $false
$stopped = $false
$task = 'RCM sign-in'
$config = Join-Path $env:APPDATA 'RayClusterManager\config.json'
$port = 8866
try { $saved = [int](Get-Content -LiteralPath $config -Raw -Encoding UTF8 | ConvertFrom-Json).temp_port; if ($saved -ge 1 -and $saved -le 65535) { $port = $saved } } catch { }
$korean = (Get-UICulture).Name -like 'ko*'

function L([string]$en, [string]$ko) { if ($korean) { $ko } else { $en } }
function Step([string]$text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Note([string]$text) { Write-Host "  ! $text" -ForegroundColor Yellow }
function Wait-Enter { Read-Host (L 'Press Enter to close this window' '엔터를 누르면 이 창이 닫힙니다') | Out-Null }

function Test-Admin {
    $me = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
    return $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-RcmHealth {
    try { return Invoke-RestMethod -Uri "http://127.0.0.1:$port/health" -TimeoutSec 3 } catch { return $null }
}

# Only the installed copy; a program of the same name elsewhere is left alone.
function Get-Rcm { Get-Process -Name 'RayClusterManager' -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $target } }
function Stop-Rcm {
    Get-Rcm | Stop-Process -Force
    for ($i = 0; $i -lt 20 -and (Get-Rcm); $i++) { Start-Sleep -Milliseconds 500 }
    if (Get-Rcm) { throw (L 'The running RCM could not be closed.' '실행 중인 RCM을 닫지 못했습니다.') }
}

# Everything that can stop the installation is checked before anything changes.
function Assert-CanInstall {
    if (-not [Environment]::Is64BitOperatingSystem) { throw (L '64-bit Windows is required.' '64비트 Windows가 필요합니다.') }
    if ([Environment]::OSVersion.Version.Build -lt 17763) { throw (L 'Windows 10 (1809) or later is required.' 'Windows 10 (1809) 이상이 필요합니다.') }
    foreach ($name in 'RayClusterManager.exe', 'RayClusterManager.exe.sha256', 'apps.json', 'tasks.json') {
        if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $name))) {
            throw (L "$name is missing. Extract the whole ZIP again. Your antivirus may also have quarantined it." "$name 파일이 없습니다. ZIP을 다시 풀어 주세요. 백신이 검역했을 수도 있습니다.")
        }
    }
    $script:expected = (Get-Content -LiteralPath "$source.sha256" -Raw).Trim()
    if ((Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash -ne $expected) {
        throw (L 'The program file is damaged. Download the ZIP again.' '프로그램 파일이 손상되었습니다. ZIP을 다시 내려받아 주세요.')
    }
    if ($env:ProgramFiles -ne 'C:\Program Files') { throw (L 'Windows must be installed on drive C:.' 'Windows가 C: 드라이브에 설치된 PC만 지원합니다.') }
    $policy = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy' -ErrorAction SilentlyContinue
    if ($policy -and $policy.PSObject.Properties['VerifiedAndReputablePolicyState'] -and $policy.VerifiedAndReputablePolicyState -eq 1) {
        throw (L 'Smart App Control is on, and it blocks programs without a code signature. RCM cannot be installed on this PC.' 'Windows의 「스마트 앱 컨트롤」이 켜져 있어 서명 없는 프로그램이 차단됩니다. 이 PC에는 설치할 수 없습니다.')
    }
    foreach ($c in @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)) {
        $p = Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue
        if ($p -and -not ($p.ProcessName -eq 'RayClusterManager' -and (-not $p.Path -or $p.Path -eq $target))) {
            throw (L "Another program ($($p.ProcessName)) already uses port $port." "다른 프로그램($($p.ProcessName))이 포트 $port 를 쓰고 있어 설치할 수 없습니다.")
        }
    }
}

try {
    if ($CheckOnly) {
        Assert-CanInstall
        Write-Host (L 'This PC can take RCM. Nothing was changed.' '설치 전 확인 통과. 바뀐 것은 없습니다.') -ForegroundColor Green
        exit 0
    }
    if (-not (Test-Admin)) {
        Write-Host (L 'Windows will ask for administrator permission. Choose Yes.' '관리자 권한을 묻는 창이 뜨면 「예」를 눌러 주세요.')
        $line = '-NoProfile -ExecutionPolicy Bypass -File "{0}" -ForProfile "{1}"' -f $PSCommandPath, $env:USERPROFILE
        try { $child = Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList $line -PassThru; $null = $child.Handle; $child.WaitForExit() }
        catch { throw (L 'Permission was not given, so nothing was installed.' '관리자 권한이 승인되지 않아 설치하지 않았습니다.') }
        exit $child.ExitCode
    }
    if ($ForProfile -and $ForProfile -ne $env:USERPROFILE) {
        throw (L 'The Windows account you are signed in with is not an administrator. Sign in with an administrator account and try again.' '지금 로그인한 Windows 계정이 관리자가 아닙니다. 관리자 계정으로 로그인한 뒤 설치해 주세요.')
    }

    Step (L 'Checking this PC' '설치할 수 있는지 확인합니다')
    Assert-CanInstall

    # RCM runs elevated, so its files go where only administrators can write.
    Step (L "Copying the program to $folder" "프로그램을 $folder 에 복사합니다")
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
    foreach ($name in 'apps.json', 'tasks.json') {
        $to = Join-Path $folder $name
        if (-not (Test-Path -LiteralPath $to)) { Copy-Item -LiteralPath (Join-Path $PSScriptRoot $name) -Destination $to }
    }
    $guide = Join-Path (Split-Path -Parent $PSScriptRoot) 'AI_GUIDE.md'
    if (Test-Path -LiteralPath $guide) { Copy-Item -LiteralPath $guide -Destination $folder -Force }
    $new = "$target.new"
    Copy-Item -LiteralPath $source -Destination $new -Force
    if ((Get-FileHash -LiteralPath $new -Algorithm SHA256).Hash -ne $expected) { throw (L "The copy is damaged: $new" "복사가 잘못되었습니다: $new") }
    Step (L 'Closing RCM if it is running' '실행 중인 RCM이 있으면 닫습니다')
    $stopped = [bool](Get-Rcm)
    Stop-Rcm
    if (Test-Path -LiteralPath $target) { Move-Item -LiteralPath $target -Destination $previous -Force; $replaced = $true }
    Move-Item -LiteralPath $new -Destination $target -Force
    Unblock-File -LiteralPath $target

    $tailscale = Test-Path -LiteralPath (Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe')
    $rule = 'RCM-Tailscale-In-8866'
    Get-NetFirewallRule -Name $rule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    if ($tailscale) {
        Step (L 'Firewall: only PCs in your Tailscale network may connect' '방화벽: 내 Tailscale 네트워크의 PC만 접속할 수 있게 합니다')
        New-NetFirewallRule -Name $rule -DisplayName $rule -Direction Inbound -Protocol TCP -LocalPort $port `
            -Program $target -RemoteAddress '100.64.0.0/10' -Action Allow | Out-Null
    }

    if ($null -eq (Get-Service -Name 'PawnIO' -ErrorAction SilentlyContinue)) {
        Write-Host ''
        Write-Host (L '  CPU temperature needs PawnIO, a free driver by another author. Everything else works without it.' '  CPU 온도를 보려면 PawnIO라는 무료 드라이버(다른 제작자)가 필요합니다. 나머지 기능은 없어도 됩니다.')
        if ((Read-Host (L '  Install PawnIO now? [Y/N]' '  지금 설치할까요? [Y/N]')) -match '^[Yyㅛ]') {
            if (Get-Command 'winget' -ErrorAction SilentlyContinue) {
                Step (L 'Installing PawnIO (about a minute)' 'PawnIO 설치 중입니다 (1분쯤 걸립니다)')
                $ErrorActionPreference = 'Continue'
                & winget install --id namazso.PawnIO -e --source winget --silent --accept-package-agreements --accept-source-agreements | Out-Null
                $ErrorActionPreference = 'Stop'
            }
            if ($null -eq (Get-Service -Name 'PawnIO' -ErrorAction SilentlyContinue)) {
                Note (L 'PawnIO was not installed. RCM works, but CPU temperature stays empty. You can get it from https://pawnio.eu' 'PawnIO가 설치되지 않았습니다. RCM은 그대로 쓸 수 있고 CPU 온도만 비어 보입니다. https://pawnio.eu 에서 받을 수 있습니다.')
            }
        }
    }

    Step (L 'Starting RCM' 'RCM을 켭니다')
    Start-Process -FilePath $target -WorkingDirectory $folder
    $health = $null
    for ($i = 0; $i -lt 45 -and -not $health; $i++) {
        Start-Sleep -Seconds 2
        $health = Get-RcmHealth
        if ($health -and ($health.binary -ne $target -or $health.sha256 -ne $expected)) { $health = $null }   # not the copy made here
    }
    Write-Host ''
    if (-not $health) {
        $log = Join-Path $env:APPDATA 'RayClusterManager\ray_monitor.log'
        throw (L "RCM was copied but did not answer within 90 seconds. Check whether your antivirus blocked it. Log: $log" "설치는 끝났지만 RCM이 90초 안에 응답하지 않았습니다. 백신이 막았는지 확인해 주세요. 기록 파일: $log")
    }
    Write-Host (L "Done. RCM $($health.version) is running." "설치가 끝났고 RCM $($health.version)이 정상 작동합니다.") -ForegroundColor Green
    Write-Host (L 'Closing its window keeps it running in the notification area.' '창을 닫아도 화면 오른쪽 아래 알림 영역에서 계속 실행됩니다.')
    $auto = $null
    for ($i = 0; $i -lt 15 -and -not $auto; $i++) { $auto = Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue; if (-not $auto) { Start-Sleep -Seconds 1 } }
    if ($auto) { Write-Host (L 'It starts by itself when you sign in to Windows. Settings > General turns that off.' 'Windows에 로그인하면 자동으로 시작합니다. Settings > General에서 끌 수 있습니다.') }
    else { Note (L 'It will not start by itself. Settings > General can turn that on.' '자동 시작이 등록되지 않았습니다. Settings > General에서 켤 수 있습니다.') }
    if (-not $tailscale) {
        Note (L 'Tailscale is not installed, so only this PC is shown. To see several PCs, install Tailscale and run Install.cmd once more.' 'Tailscale이 없어 이 PC만 보입니다. 여러 PC를 보려면 Tailscale을 설치한 뒤 Install.cmd를 한 번 더 실행해 주세요.')
    }
    Wait-Enter
    exit 0
}
catch {
    Write-Host ''
    Write-Host ((L 'Not installed: ' '설치하지 못했습니다: ') + $_.Exception.Message) -ForegroundColor Red
    if ($replaced) {
        try {
            Stop-Rcm
            Move-Item -LiteralPath $previous -Destination $target -Force
            Write-Host (L 'The version you had before was put back.' '이전에 쓰던 버전으로 되돌렸습니다.')
        }
        catch { Note (L "Your previous version is kept at $previous" "이전 버전은 $previous 에 있습니다") }
    }
    if (-not $CheckOnly) { Remove-Item -LiteralPath "$target.new" -Force -ErrorAction SilentlyContinue }
    if ($stopped -and (Test-Path -LiteralPath $target) -and -not (Get-Rcm)) { Start-Process -FilePath $target -WorkingDirectory $folder }
    if ((Test-Admin) -and -not $CheckOnly) { Wait-Enter }
    exit 1
}
