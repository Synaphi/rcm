# Removes RCM. Double-click Uninstall.cmd to run it.
[CmdletBinding()]
param([string]$ForProfile = '')
$ErrorActionPreference = 'Stop'
$folder = 'C:\Program Files\RayClusterManager'
$exe = Join-Path $folder 'RayClusterManager.exe'
$settings = Join-Path $env:APPDATA 'RayClusterManager'
$korean = (Get-UICulture).Name -like 'ko*'
function L([string]$en, [string]$ko) { if ($korean) { $ko } else { $en } }
$code = 0
try {
    $me = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        $line = '-NoProfile -ExecutionPolicy Bypass -File "{0}" -ForProfile "{1}"' -f $PSCommandPath, $env:USERPROFILE
        $child = Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList $line -PassThru; $null = $child.Handle; $child.WaitForExit()
        exit $child.ExitCode
    }
    if ($ForProfile -and $ForProfile -ne $env:USERPROFILE) { throw (L 'Sign in with the administrator account that installed RCM.' 'RCM을 설치한 관리자 계정으로 로그인한 뒤 실행해 주세요.') }
    if (-not (Test-Path -LiteralPath $exe)) { throw (L "RCM is not installed: $exe" "설치된 RCM이 없습니다: $exe") }

    # Only the installed copy; a program of the same name elsewhere is left alone.
    Get-Process -Name 'RayClusterManager' -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe } | Stop-Process -Force
    Start-Sleep -Seconds 2
    Get-ScheduledTask -TaskName 'RCM sign-in' -ErrorAction SilentlyContinue |
        Where-Object { @($_.Actions)[0].Execute -eq $exe } | Unregister-ScheduledTask -Confirm:$false
    $run = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    $value = (Get-ItemProperty -LiteralPath $run -ErrorAction SilentlyContinue).RayClusterManager
    if ($value -and $value.Trim('"') -eq $exe) { Remove-ItemProperty -LiteralPath $run -Name 'RayClusterManager' }
    Get-NetFirewallRule -Name 'RCM-Tailscale-In-8866' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Remove-Item -LiteralPath $exe -Force
    Remove-Item -LiteralPath (Join-Path $folder 'RayClusterManager.previous.exe') -Force -ErrorAction SilentlyContinue

    Write-Host (L 'Settings, logs and scripts you added are still here:' '설정, 기록, 직접 추가한 작업 스크립트가 남아 있습니다:')
    Write-Host "  $folder"
    Write-Host "  $settings"
    if ((Read-Host (L 'Delete these too? [Y/N]' '이것도 모두 지울까요? [Y/N]')) -match '^[Yyㅛ]') {
        foreach ($path in $folder, $settings) { if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Recurse -Force } }
    }
    Write-Host (L 'RCM was removed. PawnIO and Tailscale were left in place.' 'RCM을 제거했습니다. PawnIO와 Tailscale은 그대로 두었습니다(설정 > 앱에서 지울 수 있습니다).') -ForegroundColor Green
}
catch { Write-Host ((L 'Not removed: ' '제거하지 못했습니다: ') + $_.Exception.Message) -ForegroundColor Red; $code = 1 }
Read-Host (L 'Press Enter to close this window' '엔터를 누르면 이 창이 닫힙니다') | Out-Null
exit $code
