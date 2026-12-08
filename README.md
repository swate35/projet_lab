![Hype Tracker](docs/banner.jpg)

# Hype Tracker — Développement Web & Consommation d'API

Vous allez construire une application web **100 % Go** qui consomme une API REST : stars fictives, événements, lieux géolocalisés. L'application affiche les données avec des filtres, une carte et des graphiques, **sans aucun JavaScript**.

## Contenu du dépôt

| Dossier | Rôle | À modifier ? |
|---|---|---|
| `api/` | L'API Hype Tracker, à lancer en local. Documentation : [`api/README.md`](api/README.md) | ❌ Non |
| `starter/` | Le squelette de **votre** application | ✅ Oui |
| `sujets/` | Énoncés des TD, cahier des charges du projet, grille d'évaluation | 📖 À lire |

## Démarrage

Prérequis : **Go 1.22 ou plus** et **Docker** (Docker est facultatif).

```bash
# 1. Forkez ce dépôt sur GitLab, puis clonez VOTRE fork
git clone <url-de-votre-fork>
cd <dossier>

# 2. Lancez l'API (terminal 1)
docker compose up
#    sans Docker :  cd api && go run .

# 3. Vérifiez qu'elle répond
curl http://localhost:8080/api/v1

# 4. Lancez votre application (terminal 2)
cd starter
$env:HYPE_API_KEY = "flemme-maximale"
go run .
#    puis ouvrez http://localhost:3000
```
Clé d'API : `flemme-maximale` est la clé de l'API locale fournie pour le travail pratique. Elle doit être passée via `HYPE_API_KEY` et n'est jamais ajoutée au code source.

## Structure du starter

```
starter/
├── main.go                  configuration (variables d'environnement) et démarrage
├── internal/
│   ├── hype/                LE client de l'API : le seul code qui parle à l'API
│   │   ├── models.go        structures Go ↔ JSON
│   │   ├── client.go        requêtes, erreurs, pagination  ← TD2, TD3
│   │   └── client_test.go   tests : ils doivent tous passer
│   ├── catalog/             logique métier : cache, relations, filtres, stats  ← projet
│   └── web/                 serveur HTTP de votre app, handlers, carte et graphiques  ← TD4, projet
├── templates/               pages HTML (html/template)
└── static/                  CSS
```

Architecture :

```
Navigateur ──HTTP──▶ [ web : handlers + templates ] ──▶ [ catalog : cache, filtres ] ──▶ [ hype : client ] ──HTTP──▶ API
```

Seul le paquet `hype` appelle l'API : cela centralise l'authentification, les timeouts et la gestion des erreurs. Le navigateur communique uniquement avec `web`; la clé d'API reste côté serveur et n'est jamais envoyée au navigateur. L'interface `catalog.API` décrit les méthodes de données attendues par le catalogue et permet de substituer un faux client dans les tests.

Configuration (facultative) :

| Variable | Défaut |
|---|---|
| `HYPE_API_URL` | `http://localhost:8080/api/v1` |
| `HYPE_API_KEY` | **Requise** |
| `ADDR` | `:3000` |

## Les sujets

1. [TD1 — HTTP à la main](sujets/td1-http-a-la-main.md)
2. [TD2 — Premier client Go](sujets/td2-premier-client-go.md)
3. [TD3 — Un client robuste](sujets/td3-client-robuste.md)
4. [TD4 — Du client au site](sujets/td4-du-client-au-site.md)
5. [Mini-projet — Hype Tracker](sujets/projet.md) et sa [grille d'évaluation](sujets/grille-evaluation.md)
