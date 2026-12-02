# Lance le site Apex sur ce PC et affiche les adresses où il est joignable.
# Usage (depuis la racine du projet) :  powershell -ExecutionPolicy Bypass -File deploy\windows\start-site.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root

if (-not (Test-Path '.env')) {
    throw "Fichier .env absent. Copie deploy\windows\apex.env.windows.example vers .env puis adapte-le."
}

$port = 8000
$portLine = Select-String -Path '.env' -Pattern '^\s*PORT\s*=\s*(\d+)' | Select-Object -First 1
if ($portLine) { $port = [int]$portLine.Matches[0].Groups[1].Value }

Write-Host "Le site sera joignable sur :" -ForegroundColor Cyan
Get-NetIPAddress -AddressFamily IPv4 |
    Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
    ForEach-Object { Write-Host ("  http://{0}:{1}   ({2})" -f $_.IPAddress, $port, $_.InterfaceAlias) }
Write-Host "Journal pour Wazuh : $root\logs\siem.jsonl (sauf SIEM_LOG_FILE dans .env)" -ForegroundColor Cyan
Write-Host "Ctrl+C pour arrêter." -ForegroundColor DarkGray

python server.py
