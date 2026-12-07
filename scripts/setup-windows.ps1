#!/usr/bin/env pwsh
#===============================================================================
# scripts/setup-windows.ps1
#
# Windows 11 host setup for JARVIS (WSL2 Ubuntu 26.04).
#
# Run as Administrator:
#   .\scripts\setup-windows.ps1
#
# This script:
#   1. Verifies WSL2 is installed and running
#   2. Verifies Docker Desktop WSL2 integration for Ubuntu-26.04
#   3. Creates a Windows Defender firewall rule for port 8000
#   4. Prints the WSL2 IP address for accessing JARVIS from Windows
#===============================================================================

[CmdletBinding()]
param(
    [switch]$SkipFirewall,
    [string]$DistroName = "Ubuntu-26.04",
    [int]$ApiPort = 8000
)

$ErrorActionPreference = "Stop"

Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "JARVIS — Windows 11 Host Setup (WSL2)" -ForegroundColor Cyan
Write-Host "==============================================" -ForegroundColor Cyan

#--------------------------------------------------------------------------
# Helper functions
#--------------------------------------------------------------------------
function Test-IsAdmin {
    $currentUser = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($currentUser)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-WslInstalled {
    try {
        $output = wsl --list --verbose 2>$null
        return $output -match $DistroName
    } catch {
        return $false
    }
}

function Test-DistroRunning {
    try {
        $output = wsl --list --verbose 2>$null
        return ($output -match $DistroName) -and ($output -match "Running")
    } catch {
        return $false
    }
}

function Get-WslIpAddress {
    try {
        $output = wsl -d $DistroName ip addr show eth0 2>$null
        if ($output -match "inet\s+([\d.]+)") {
            return $matches[1]
        }
    } catch {}
    return $null
}

#--------------------------------------------------------------------------
# Pre-flight checks
#--------------------------------------------------------------------------

# Must run as Administrator for firewall rules
if (-not (Test-IsAdmin)) {
    Write-Warning "Not running as Administrator. Firewall rule creation will be skipped."
    Write-Host "Re-run with: PowerShell -Command `"Start-Process powershell -Verb RunAs -ArgumentList '-ExecutionPolicy Bypass -File `".\scripts\setup-windows.ps1`"`"'" -ForegroundColor Yellow
}

# Check WSL2 is installed
Write-Host "`n[1/5] Checking WSL2 installation..." -ForegroundColor Yellow
if (-not (Test-WslInstalled)) {
    Write-Error "WSL2 distribution '$DistroName' is not installed."
    Write-Host "Install with: wsl --install -d $DistroName" -ForegroundColor Yellow
    exit 1
}
Write-Host "  WSL2 distribution '$DistroName' is installed." -ForegroundColor Green

# Check distro is running
Write-Host "`n[2/5] Checking WSL2 distribution status..." -ForegroundColor Yellow
if (-not (Test-DistroRunning)) {
    Write-Host "  Starting '$DistroName'..." -ForegroundColor Yellow
    wsl -d $DistroName 2>$null | Out-Null
    Start-Sleep -Seconds 5
    if (-not (Test-DistroRunning)) {
        Write-Error "WSL2 distribution '$DistroName' is not running."
        exit 1
    }
}
Write-Host "  WSL2 distribution '$DistroName' is running." -ForegroundColor Green

# Check Docker Desktop
Write-Host "`n[3/5] Checking Docker Desktop..." -ForegroundColor Yellow
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Warning "Docker CLI not found in PATH. Install Docker Desktop from https://www.docker.com/products/docker-desktop/"
} else {
    $dockerVersion = docker version --format '{{.Client.Version}}' 2>$null
    Write-Host "  Docker CLI version: $dockerVersion" -ForegroundColor Green
}

# Check Docker WSL integration
Write-Host "`n[4/5] Checking Docker WSL2 integration..." -ForegroundColor Yellow
try {
    $wslIntegration = docker context ls --format '{{.Name}} {{.Platform}}' 2>$null
    if ($wslIntegration -match "desktop-linux") {
        Write-Host "  Docker Desktop WSL2 integration is active." -ForegroundColor Green
    } else {
        Write-Warning "Docker Desktop WSL2 integration may not be configured."
        Write-Host "  In Docker Desktop: Settings → Resources → WSL Integration → enable '$DistroName'" -ForegroundColor Yellow
    }
} catch {
    Write-Warning "Could not verify Docker WSL2 integration."
}

# Get WSL2 IP address
Write-Host "`n[5/5] Retrieving WSL2 IP address..." -ForegroundColor Yellow
$wslIp = Get-WslIpAddress
if ($wslIp) {
    Write-Host "  WSL2 IP address: $wslIp" -ForegroundColor Green
    Write-Host "  JARVIS API URL:  http://$wslIp:$ApiPort/health" -ForegroundColor Green
    Write-Host "  JARVIS Dashboard: http://$wslIp:$ApiPort/dashboard" -ForegroundColor Green
} else {
    Write-Warning "Could not retrieve WSL2 IP address. Run 'wsl --ipconfig' manually."
}

#--------------------------------------------------------------------------
# Windows Defender Firewall rule
#--------------------------------------------------------------------------

if ($SkipFirewall) {
    Write-Host "`nSkipping firewall rule creation (-SkipFirewall)." -ForegroundColor Yellow
} else {
    Write-Host "`nConfiguring Windows Defender Firewall..." -ForegroundColor Yellow

    if (-not (Test-IsAdmin)) {
        Write-Warning "Skipping firewall rule (not running as Administrator)."
    } else {
        $ruleName = "JARVIS API (WSL2)"
        $existing = Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue

        if ($existing) {
            Write-Host "  Firewall rule '$ruleName' already exists." -ForegroundColor Green
        } else {
            try {
                New-NetFirewallRule `
                    -DisplayName $ruleName `
                    -Name "JARVISAPI_WSL2" `
                    -Description "Inbound rule for JARVIS API running in WSL2 Ubuntu-26.04 on port $ApiPort" `
                    -Direction Inbound `
                    -Protocol TCP `
                    -LocalPort $ApiPort `
                    -Action Allow `
                    -Enabled True `
                    -Profile Any

                Write-Host "  Firewall rule '$ruleName' created for port $ApiPort." -ForegroundColor Green
            } catch {
                Write-Warning "Failed to create firewall rule: $($_.Exception.Message)"
            }
        }
    }
}

#--------------------------------------------------------------------------
# Summary
#--------------------------------------------------------------------------

Write-Host "`n==============================================" -ForegroundColor Cyan
Write-Host "Windows 11 Host Setup Complete" -ForegroundColor Cyan
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Next steps (inside Ubuntu 26.04):" -ForegroundColor Yellow
Write-Host "  1. cd zjavis"
Write-Host "  2. cp .env.example .env   # customize JARVIS_APP_SECRET"
Write-Host "  3. ./scripts/setup-wsl2.sh"
Write-Host "  4. make ci                # run full validation"
Write-Host "  5. docker-compose up --build"
Write-Host ""
Write-Host "Access JARVIS from Windows:" -ForegroundColor Yellow
if ($wslIp) {
    Write-Host "  http://$wslIp:$ApiPort/health" -ForegroundColor Green
    Write-Host "  http://localhost:$ApiPort/health    (WSL2 localhost forwarding)" -ForegroundColor Green
} else {
    Write-Host "  Run 'wsl --ipconfig' to get the WSL2 IP address" -ForegroundColor Yellow
}
Write-Host ""
