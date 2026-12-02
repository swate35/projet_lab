# ApexCrypto Cyber Lab

Laboratoire pédagogique de cryptomonnaie fictive. Le serveur utilise Flask et PostgreSQL, et l'interface HTML/CSS/JavaScript est servie comme template Jinja. Soldes, transactions et adresses sont simulés : aucun fonds ni portefeuille blockchain réel n'est connecté.

Les cours sont fictifs et partagés par tous les comptes : ils sont stockés en base et vus à l'identique par tous les clients. Les achats font légèrement monter le cours de l'actif et les ventes le font baisser; une variation aléatoire chaque seconde, avec de rares mouvements plus marqués, simule les imprévus du marché. Les transactions sont valorisées avec le cours lu côté serveur, pas avec un prix fourni par le navigateur.

Les soldes et le trading sont en EUR (paires `ETH/EUR`, etc.). Le sélecteur de devise en haut de page (EUR, USD, USDT) ne change que l'affichage, avec des taux simulés (1 EUR = 1,08 USD = 1,08 USDT) : il n'y a plus de convertisseur. Les anciens soldes USDT/USD sont reportés sur le solde EUR au premier lancement.

## Interface

Le design suit une ligne sobre à la Apple / Trade Republic : thème sombre ou clair (bouton lune/soleil, mémorisé dans le navigateur, thème du système par défaut), grands chiffres, graphique en ligne ou en bougies, bandeau de cours défilant et barre de navigation en bas sur mobile. Les couleurs sont des variables CSS dans `styles.css`; après avoir changé des classes Tailwind, relance `npm run build:css`. Redémarre le serveur après une modification de `index.html` (les templates sont mis en cache).

## Compte

Un clic sur l'avatar (en haut à droite) ouvre la page Compte : photo de profil (envoyée, recadrée en carré 256 px dans le navigateur, vérifiée côté serveur par ses octets et limitée à 400 Ko), changement d'adresse e-mail et de mot de passe (mot de passe actuel exigé, essais limités, autres sessions déconnectées). Le logo est `logo.svg`.

## Temps réel

Le navigateur ouvre un flux Server-Sent Events (`/api/stream`) : cours, dernières transactions de tous les clients, portefeuille et ordres du compte (et inspecteur de base pour l'admin) sont poussés dès qu'ils changent, deux fois par seconde au plus. Les bougies du graphique (1m, 5m, 15m, 1h) sont calculées par le serveur depuis l'historique de cours partagé (`/api/market/candles`). Si le flux se coupe, l'interface bascule sur un sondage `/api/market` toutes les 3 secondes et se reconnecte seule. Le carnet d'ordres est une profondeur simulée autour du cours, pas un vrai carnet.

## Lancement local

Prérequis : Python 3 et un serveur PostgreSQL accessible.

1. Crée une base PostgreSQL vide, par exemple `apexcrypto`.
2. Depuis ce dossier, installe les dépendances :

   ```powershell
   python -m pip install -r requirements.txt
   ```

3. Crée un fichier `.env` à la racine du projet et ajoute cette configuration d'exemple :

   ```dotenv
   APP_ENV=development
   COOKIE_SECURE=0
   DATABASE_URL=postgresql://apex_user:mot_de_passe@127.0.0.1:5432/apexcrypto
   FLASK_SECRET_KEY=remplacer_par_une_cle_aleatoire
   ```

   Remplace `apex_user`, `mot_de_passe` et `apexcrypto` par l'utilisateur, le mot de passe et le nom de ta base PostgreSQL. Si le mot de passe contient des caractères spéciaux (`@`, `:`, `/`, `#`, `%`), encode-les au format URL. Génère une clé Flask aléatoire d'au moins 32 caractères avec :

   ```powershell
   python -c "import secrets; print(secrets.token_hex(32))"
   ```

   Copie le résultat dans `FLASK_SECRET_KEY` et conserve la même valeur entre les redémarrages. Le fichier `.env` est ignoré par Git : ne le publie pas et n'y mets pas une clé d'API externe. `FLASK_SECRET_KEY` sert à signer les sessions Flask.

4. Crée le compte administrateur puis lance le serveur :

   ```powershell
   python server.py create-admin
   python server.py
   ```

   La commande demande le pseudo, l'adresse e-mail et un nouveau mot de passe admin (16 caractères minimum) sans l'afficher. Ouvre ensuite <http://127.0.0.1:8000>.

Au premier lancement, le schéma PostgreSQL est créé avec les tables `users`, `wallets`, `cryptos`, `transactions`, `audit_logs` et `auth_attempts`. La table `users` inclut une version d'authentification utilisée pour révoquer les sessions. Aucun compte de démonstration ni mot de passe prévisible n'est créé. Les clients s'inscrivent depuis l'interface; l'administrateur est créé uniquement par la commande locale.

La première initialisation révoque les mots de passe de démonstration connus des anciens comptes (`user1`, `alice`, `admin`) et retire le rôle administrateur du compte de démo. Les comptes existants doivent être réinitialisés avant réutilisation; `python server.py create-admin` permet de promouvoir/réinitialiser le compte correspondant au pseudo et e-mail saisis. Cette opération invalide les sessions déjà ouvertes pour ce compte.

Le fichier `apex_pro.db`, s'il est présent d'une ancienne version, n'est plus utilisé et n'est pas importé automatiquement. Conserve-le comme archive si son contenu doit être repris.

Les nouveaux utilisateurs peuvent s'inscrire depuis la fenêtre d'accueil. Chaque compte reçoit un portefeuille de démonstration crédité de 10 000 EUR fictifs.

Le CSS Tailwind est compilé et servi localement. Après avoir changé des classes Tailwind, exécute `npm install` puis `npm run build:css`; Node.js n'est pas nécessaire pour démarrer le serveur si `tailwind.css` existe déjà.

## Logs SIEM

Les événements sont enregistrés en JSONL dans `logs/siem.jsonl` et dans la table PostgreSQL `audit_logs`. Les événements comprennent les connexions réussies/refusées, les inscriptions, les transactions, les accès refusés et les erreurs applicatives. Le chemin du fichier peut être remplacé par la variable `SIEM_LOG_FILE`, pour faciliter son ingestion par l'agent SIEM de la VM.

## Déploiement de laboratoire

Le projet doit être déployé sur la VM privée désignée par le chef de projet, pas sur un hébergement partagé ni sur un poste personnel. La VM, PostgreSQL, le pare-feu, le nom de domaine privé et l'agent SIEM sont à préparer avec les groupes concernés. En dehors du mode local, `APP_ENV` vaut `production` et les cookies `Secure` sont activés par défaut, y compris si l'application est importée par WSGI. Pour écouter sur l'interface réseau de la VM, définir `HOST=0.0.0.0`, configurer HTTPS, limiter l'accès au réseau autorisé et conserver une valeur secrète stable d'au moins 32 caractères pour `FLASK_SECRET_KEY`. Le serveur intégré de Flask est destiné au développement. Sur la VM, lance l'application avec gunicorn via `wsgi.py` (qui valide la configuration et crée le schéma au démarrage) :

```bash
gunicorn -k gthread -w 2 --threads 16 -b 127.0.0.1:8000 wsgi:app
```

Place-la derrière un reverse proxy HTTPS (nginx, Caddy) qui envoie `X-Forwarded-For` et `X-Forwarded-Proto`, et définis `TRUSTED_PROXY_COUNT=1`. Sans cela, tous les clients partagent l'IP du proxy et les quotas de connexion deviennent globaux. Le flux temps réel garde une connexion ouverte par onglet : utilise des workers `gthread` comme ci-dessus et désactive la mise en tampon du proxy pour `/api/stream` (`proxy_buffering off;` avec nginx; l'application envoie déjà `X-Accel-Buffering: no`). Ne définis jamais `TRUSTED_PROXY_COUNT` si l'application est directement exposée : les en-têtes `X-Forwarded-*` seraient falsifiables.

### Site sur ce PC, Wazuh sur 192.168.245.146

Le site tourne sur ce PC et se joint par son **adresse IP actuelle** (`http://<ip>:8000`, affichée par `deploy/windows/start-site.ps1`); le serveur Wazuh du groupe SIEM est **192.168.245.146**. Les consignes demandent un accès par adresse IP, sans nom de domaine ni certificat : le site refuse par défaut les cookies non sécurisés, il faut donc accepter explicitement le HTTP clair, uniquement sur le réseau privé du labo, avec `ALLOW_INSECURE_HTTP=1`, `COOKIE_SECURE=0` et `HOST=0.0.0.0` (modèle prêt à copier : `deploy/windows/apex.env.windows.example`). Les cookies de session restent `HttpOnly` et `SameSite=Strict`, mais circulent en clair.

Le dossier [`deploy/`](deploy/README.md) contient les scripts Windows (lancer le site, ouvrir le pare-feu, installer l'agent Wazuh vers 192.168.245.146), les règles pour le serveur Wazuh (`deploy/wazuh/apex_rules.xml`) et une variante Linux (systemd + gunicorn). L'agent lit le journal JSON `logs/siem.jsonl`. Chart.js et Font Awesome sont chargés depuis des CDN : les navigateurs qui consultent le site doivent avoir accès à Internet, sinon le graphique et les icônes ne s'affichent pas.

## Périmètre sécurité

- Les mots de passe sont stockés sous forme de dérivés PBKDF2-SHA256 salés (600 000 itérations, compteur stocké dans le hash; les anciens hashs à 260 000 itérations sont migrés au prochain login). Les mots de passe prévisibles sont refusés.
- Les quotas de connexion sont calculés par couple (pseudo, IP) pour qu'un tiers ne puisse pas verrouiller le compte d'un autre; un seuil plus haut couvre la force brute distribuée. Les requêtes authentifiées modifiant l'état sont limitées à 60 par minute et par utilisateur (compteur par processus).
- La déconnexion révoque toutes les sessions du compte (`auth_version`), donc un cookie volé devient inutilisable.
- Le journal `audit_logs` n'est jamais effacé par la réinitialisation; `/api/audit` préfixe les événements envoyés par l'interface (`UI_`) pour qu'ils ne puissent pas imiter ceux du serveur. Le fichier SIEM est en rotation (10 Mo x 10).
- Les ordres ont des frais de 0,1 % du montant (proportionnels, enregistrés avec l'ordre) et un impact de prix plafonné à 0,1 % : acheter puis revendre en boucle ne crée plus de solde. Les dépôts de démo s'arrêtent à 1 000 000 EUR.
- Les dépendances sont épinglées (`pip-audit` : aucune vulnérabilité connue au 02/12/2026).
- Limite connue : les soldes sont en `DOUBLE PRECISION` (arrondis à 8 décimales côté serveur); un passage à `NUMERIC` demande une migration à planifier. L'inscription répond `409` quand le pseudo ou l'e-mail existe, ce qui permet de tester si un compte existe.
- Les cookies de session sont `HttpOnly` et `SameSite=Strict`; les modifications exigent un jeton anti-CSRF.
- Les tentatives de connexion et d'inscription sont limitées par adresse IP et identifiant, avec compteurs stockés dans PostgreSQL.
- Les sessions sont liées à une version d'authentification vérifiée côté serveur; une réinitialisation de mot de passe ou un changement de privilège invalide les sessions antérieures.
- Les réponses HTTP incluent une politique CSP et des en-têtes de sécurité; les cookies `Secure` et HSTS sont activés derrière HTTPS. Chart.js et Font Awesome restent chargés depuis des CDN épinglés par empreinte SRI.
- Les opérations de trading sont simulées, vérifiées côté serveur et enregistrées pour le SIEM.
- Les clients ne voient que leur portefeuille et leur historique (`/api/wallet/<id>` refuse l'accès au portefeuille d'un autre compte, sauf admin); le test IDOR du Cyber Audit Lab interroge cette politique et est réservé à l'administration; l'inspection globale et la réinitialisation sont réservées à l'administrateur.
- L'inspecteur de base de données, les journaux d'audit et le Cyber Audit Lab sont réservés au compte administrateur, avec contrôle d'accès également côté API.
- Les scénarios de vulnérabilité restent des simulations sans désactiver les contrôles serveur. Toute faille réelle volontaire doit être décidée avec le chef de projet et le groupe scénario avant implémentation.

Ce site est un support de cours, pas un produit financier ni une architecture de production. Ne l'utilise pas avec de vraies données, identifiants ou clés.
