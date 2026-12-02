# Autorise les connexions entrantes vers le site (port 8000) dans le pare-feu Windows.
# À lancer dans PowerShell « en tant qu'administrateur ».
# Exemple limité au réseau du labo :  .\open-firewall.ps1 -RemoteAddress 192.168.245.0/24
param(
    [int]$Port = 8000,
    [string]$RemoteAddress = 'LocalSubnet'
)
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $identity.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Lance ce script en administrateur."
}
$name = "Apex site ($Port)"
Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $name -Direction Inbound -Protocol TCP -LocalPort $Port `
    -Action Allow -RemoteAddress $RemoteAddress -Profile Any | Out-Null
Write-Host "Règle « $name » créée (source autorisée : $RemoteAddress)."
