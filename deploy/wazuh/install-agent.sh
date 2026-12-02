#!/usr/bin/env bash
# Variante Linux : installe l'agent Wazuh sur la machine Debian / Ubuntu qui héberge le site Apex et lui fait lire le journal du site.
#
# Usage (en root) :
#   bash install-agent.sh                      # manager Wazuh par défaut : 192.168.245.146
# Variables facultatives :
#   WAZUH_MANAGER (défaut : 192.168.245.146)   WAZUH_AGENT_NAME (défaut : apex-vm)
#   SIEM_LOG_FILE (défaut : /var/log/apex/siem.jsonl)
set -euo pipefail

if [[ $EUID -ne 0 ]]; then echo "Lance ce script en root." >&2; exit 1; fi
WAZUH_MANAGER="${WAZUH_MANAGER:-192.168.245.146}"   # serveur Wazuh du groupe SIEM
AGENT_NAME="${WAZUH_AGENT_NAME:-apex-vm}"
LOG_FILE="${SIEM_LOG_FILE:-/var/log/apex/siem.jsonl}"
OSSEC_CONF=/var/ossec/etc/ossec.conf

if ! command -v wazuh-control >/dev/null 2>&1 && [[ ! -x /var/ossec/bin/wazuh-control ]]; then
  apt-get update -y
  apt-get install -y curl gnupg apt-transport-https
  curl -fsSL https://packages.wazuh.com/key/GPG-KEY-WAZUH \
    | gpg --no-default-keyring --keyring gnupg-ring:/usr/share/keyrings/wazuh.gpg --import
  chmod 644 /usr/share/keyrings/wazuh.gpg
  echo "deb [signed-by=/usr/share/keyrings/wazuh.gpg] https://packages.wazuh.com/4.x/apt/ stable main" \
    > /etc/apt/sources.list.d/wazuh.list
  apt-get update -y
  WAZUH_MANAGER="$WAZUH_MANAGER" WAZUH_AGENT_NAME="$AGENT_NAME" apt-get install -y wazuh-agent
fi

# Dossier du journal (le site tourne sous l'utilisateur « apex »)
install -d -m 0755 -o apex -g apex "$(dirname "$LOG_FILE")" 2>/dev/null || install -d -m 0755 "$(dirname "$LOG_FILE")"

# Ajoute le bloc <localfile> une seule fois (avant la dernière balise fermante)
if ! grep -q 'apex-siem-localfile' "$OSSEC_CONF"; then
  python3 - "$OSSEC_CONF" "$LOG_FILE" <<'PY'
import sys

path, log_file = sys.argv[1:3]
text = open(path, encoding="utf-8").read()
block = f"""<!-- apex-siem-localfile -->
<localfile>
  <log_format>json</log_format>
  <location>{log_file}</location>
  <label key="application">apex</label>
</localfile>
"""
index = text.rindex("</ossec_config>")
open(path, "w", encoding="utf-8").write(text[:index] + block + text[index:])
PY
fi

systemctl daemon-reload
systemctl enable --now wazuh-agent
systemctl restart wazuh-agent
echo "Agent Wazuh « ${AGENT_NAME} » prêt, manager ${WAZUH_MANAGER}, journal ${LOG_FILE}."
echo "Vérifier côté serveur Wazuh : /var/ossec/bin/agent_control -l"
