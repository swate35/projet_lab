# Déploiement : le site sur ce PC, le serveur Wazuh sur 192.168.245.146

| Machine | Rôle | Adresse |
|---|---|---|
| Ce PC (Windows) | héberge le site Apex | son **adresse IP actuelle** (affichée par `start-site.ps1`), port 8000, en HTTP |
| Serveur Wazuh | reçoit les journaux du site | **192.168.245.146** |

L'agent Wazuh est installé sur le PC du site : il lit `logs\siem.jsonl` et l'envoie au serveur 192.168.245.146.
Le PC doit donc pouvoir joindre ce serveur (ports 1514/tcp et 1515/tcp) : même réseau, ou VPN du labo.
Ces scripts n'ont pas été exécutés sur la machine finale : vérifier chaque étape.

## 1. Lancer le site sur ce PC

1. Copier `deploy\windows\apex.env.windows.example` vers `.env` à la racine du projet, puis adapter
   `DATABASE_URL` (base PostgreSQL) et `FLASK_SECRET_KEY`. Le fichier active `HOST=0.0.0.0` : le site écoute sur
   toutes les interfaces, donc sur l'IP actuelle du PC, quelle qu'elle soit.
2. Créer le compte administrateur (une fois) : `python server.py create-admin`
3. Lancer :

```powershell
powershell -ExecutionPolicy Bypass -File deploy\windows\start-site.ps1
```

Le script affiche les adresses possibles, par exemple `http://10.36.0.61:8000`. Prendre celle de l'interface
(Wi-Fi, Ethernet ou VPN) que les autres machines du labo peuvent joindre.

4. Autoriser les connexions entrantes dans le pare-feu Windows (PowerShell administrateur) :

```powershell
deploy\windows\open-firewall.ps1                                    # sous-réseau local
deploy\windows\open-firewall.ps1 -RemoteAddress 192.168.245.0/24    # ou une plage précise
```

Test depuis une autre machine : `http://<ip actuelle>:8000` doit afficher la page de connexion.
Si l'adresse IP du PC change (Wi-Fi, VPN), relancer `start-site.ps1` pour voir la nouvelle.

## 2. Agent Wazuh sur ce PC

PowerShell administrateur :

```powershell
deploy\windows\install-wazuh-agent.ps1
# version précise de l'agent, alignée sur celle du serveur Wazuh :
deploy\windows\install-wazuh-agent.ps1 -Version 4.9.2
# ou avec le MSI fourni par le tableau de bord Wazuh :
deploy\windows\install-wazuh-agent.ps1 -MsiPath .\wazuh-agent.msi
```

Le script installe l'agent (manager 192.168.245.146 par défaut), ajoute une fois le bloc `<localfile>` du journal
dans `C:\Program Files (x86)\ossec-agent\ossec.conf` et redémarre le service `WazuhSvc`. La version de l'agent ne doit
pas dépasser celle du serveur.

## 3. Règles sur le serveur Wazuh (192.168.245.146)

Copier `deploy/wazuh/apex_rules.xml` vers `/var/ossec/etc/rules/apex_rules.xml`, puis :

```bash
sudo systemctl restart wazuh-manager
sudo /var/ossec/bin/agent_control -l        # l'agent apex-site-... doit apparaître « Active »
```

Les règles (identifiants 100100 à 100110) couvrent : connexion réussie / échouée, force brute (6 échecs en 60 s depuis la
même IP), limites de requêtes, accès refusés, tentative d'IDOR, transactions, rejets, erreurs applicatives et changements
sensibles de compte. Les tester avec `/var/ossec/bin/wazuh-logtest` en collant une ligne du journal avant de les
considérer valides.

Exemple de ligne du journal : `{"timestamp": "2026-12-02T10:54:17+00:00", "event": "LOGIN_FAILED", "details": "Échec de connexion pour 'bob'", "user_id": null, "source_ip": "192.168.245.50"}`

## Variante : site sur un serveur Linux

Si le site est un jour déplacé sur une VM Linux : `apex.env.example` (modèle `.env`), `apex.service` (systemd, gunicorn)
et `wazuh/install-agent.sh` (agent Wazuh Debian/Ubuntu, manager 192.168.245.146 par défaut) font la même chose
(`/opt/apex`, journal `/var/log/apex/siem.jsonl`) :

```bash
sudo WAZUH_AGENT_NAME=apex-vm bash /opt/apex/deploy/wazuh/install-agent.sh
sudo ufw allow from <réseau du labo> to any port 8000 proto tcp
```
