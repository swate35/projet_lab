# Installe l'agent Wazuh sur ce PC (qui héberge le site) et l'enrôle auprès du serveur Wazuh.
# À lancer dans PowerShell « en tant qu'administrateur ».
#
#   .\install-wazuh-agent.ps1                         # serveur 192.168.245.146
#   .\install-wazuh-agent.ps1 -MsiPath C:\wazuh-agent.msi
#
# La version de l'agent ne doit pas dépasser celle du serveur Wazuh : à défaut de -MsiPath,
# le script télécharge la version donnée par -Version (à aligner sur celle du serveur).
param(
    [string]$Manager = '192.168.245.146',
    [string]$AgentName = "apex-site-$env:COMPUTERNAME",
    [string]$Version = '4.9.2',
    [string]$MsiPath = '',
    [string]$LogFile = ''
)
$ErrorActionPreference = 'Stop'

$identity = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $identity.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Lance ce script en administrateur."
}

$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $LogFile) { $LogFile = Join-Path $root 'logs\siem.jsonl' }
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $LogFile) | Out-Null

$ossec = 'C:\Program Files (x86)\ossec-agent\ossec.conf'
if (-not (Test-Path $ossec)) {
    if (-not $MsiPath) {
        $MsiPath = Join-Path $env:TEMP "wazuh-agent-$Version-1.msi"
        $url = "https://packages.wazuh.com/4.x/windows/wazuh-agent-$Version-1.msi"
        Write-Host "Téléchargement de $url"
        Invoke-WebRequest -Uri $url -OutFile $MsiPath -UseBasicParsing
    }
    Write-Host "Installation de l'agent (manager $Manager, nom $AgentName)"
    $arguments = "/i `"$MsiPath`" /q WAZUH_MANAGER=`"$Manager`" WAZUH_AGENT_NAME=`"$AgentName`" WAZUH_REGISTRATION_SERVER=`"$Manager`""
    $install = Start-Process -FilePath msiexec.exe -ArgumentList $arguments -Wait -PassThru
    if ($install.ExitCode -ne 0) { throw "msiexec a échoué (code $($install.ExitCode))." }
}

# Ajoute le bloc <localfile> du journal du site, une seule fois, avant la dernière balise fermante.
$conf = [System.IO.File]::ReadAllText($ossec)
if ($conf -notmatch 'apex-siem-localfile') {
    $block = @"
<!-- apex-siem-localfile -->
<localfile>
  <log_format>json</log_format>
  <location>$LogFile</location>
  <label key="application">apex</label>
</localfile>

"@
    $index = $conf.LastIndexOf('</ossec_config>')
    $conf = $conf.Substring(0, $index) + $block + $conf.Substring($index)
    [System.IO.File]::WriteAllText($ossec, $conf, (New-Object System.Text.UTF8Encoding($false)))
}

Restart-Service -Name WazuhSvc -ErrorAction Stop
Get-Service -Name WazuhSvc | Format-Table Name, Status -AutoSize
Write-Host "Agent « $AgentName » lancé, manager $Manager, journal $LogFile."
Write-Host "Vérifier sur le serveur Wazuh : /var/ossec/bin/agent_control -l"
