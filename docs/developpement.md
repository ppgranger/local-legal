# Développer et tester Public AI

[Accueil](../README.md) · [Thésaurus des métiers](../AGENTS.md) · [Guide d’utilisation](../README.fr.md) · [Administration](administration.md) · [Installation](installation.md) · [API](api.md) · [Modèles](modeles.md)

L’installation standard passe par Docker Compose et les lanceurs de la racine. Cette page s’adresse aux personnes qui modifient le projet. Les commandes de développement utilisent un terminal Bash depuis la racine du dépôt.

## Où intervenir

| Sujet | Fichiers à consulter |
| --- | --- |
| Interface et rendu des références | [Structure HTML](../backend/frontend/index.html), [interactions](../backend/frontend/app.js), [rendu](../backend/frontend/render.js), [styles](../backend/frontend/styles.css) |
| Serveur et sessions | [API FastAPI](../backend/app.py), [sessions](../backend/auth.py), [mots de passe](../backend/credentials.py), [clés nominatives](../backend/accounts.py) |
| Comptes, groupes et journal | [Console](../backend/frontend/admin.js), [contrat des requêtes](../backend/directory.py), [transactions et calcul des droits](../backend/directory_store.py) |
| Documents personnels | [Interface](../backend/frontend/personal.js), [routes](../backend/personal.py), [stockage et quotas](../backend/personal_store.py) |
| Application et démo | [Requêtes HTTP](../backend/frontend/api.js), [simulation locale](../demo/transport.js), [générateur](../demo/build.py), [tests de la démo](../demo/test_pages.py) |
| Fichiers et reconnaissance de texte | [Accès au corpus](../backend/corpus.py), [extraction](../backend/extract.py), [surveillance](../backend/watcher.py) |
| Pièces jointes aux conversations | [Lecture et sélection des passages](../backend/attachments.py), [stockage par fil](../backend/conversations.py), [tests d’envoi et de réutilisation](../backend/tests/test_chat_attachments.py) |
| Sites publics | [Parcours](../backend/sitecrawl.py), [copie locale](../backend/siteindex.py), [classement des pages](../backend/sitesearch.py), [recherche ponctuelle par mots-clés](../backend/websearch.py) |
| Recherche et persistance | [Schéma et migrations](../backend/db.py), [indexation](../backend/indexer.py), [vecteurs](../backend/embeddings.py), [recherche hybride](../backend/rag.py), [historique](../backend/conversations.py) |
| Réponse et contrôle | [Conversation et flux](../backend/assistant.py), [vérification et corrections](../backend/verifier.py), [appels aux modèles locaux](../backend/runtime.py) |
| Installation et configuration | [Lanceur](../deploy/manage.py), [stockage](../deploy/storage.py), [profils matériels](../backend/hardware.py), [configuration du service](../backend/config.py), [services Docker](../docker-compose.yml) |

Le nom `affaires` désigne les bases documentaires dans le code, la base de données et l’API. Le serveur FastAPI expose les fichiers statiques et les routes HTTP sur la même origine. Le conteneur lance un seul processus pour partager en mémoire les sessions et les tâches de surveillance.

## Conception et style Python

Pour évaluer les principes SOLID, suivez une modification de bout en bout. Par exemple, changer la règle de cumul des groupes concerne le calcul des droits dans `directory_store.py`. Le serveur relit ces droits à chaque requête. La vue d’administration en donne un aperçu, sans pouvoir autoriser une opération. Vérifiez le retrait d’une base avec une session déjà ouverte.

Les routes valident les requêtes. Les modules de stockage reçoivent une connexion et les opérations liées partagent une transaction. Le calcul des mots de passe s’exécute hors de la boucle réseau. Dans le navigateur, la démo conserve les mêmes écrans et remplace les appels au serveur par une simulation en mémoire.

Cette séparation reste partielle. Des routes utilisent directement le pool PostgreSQL. Dans `assistant.py`, la préparation du contexte, la génération et le contrôle de réponse restent étroitement liés. Pour les faire évoluer, isolez d’abord le comportement visé avec un test de flux.

Le [guide Python de Google](https://google.github.io/styleguide/pyguide.html) sert de référence pour les nouveaux modules. La CI contrôle les annotations, les docstrings selon la convention Google et la limite de 80 colonnes sur les fichiers indiqués ci-dessous. Le formateur général reste configuré à 100 colonnes. Les contrôles automatiques ne couvrent ni tout le guide ni la conception des modules.

## Préparer un environnement isolé

L’intégration continue teste le serveur sous Python 3.12, 3.14 et 3.15. L’[image Docker](../backend/Dockerfile) utilise Python 3.15. Le minimum de Python 3.9 indiqué pour l’installation concerne les scripts de gestion de l’hôte. Utilisez un terminal dédié pour ne pas réutiliser les réglages de test lors d’une opération sur le serveur.

```bash
python3.15 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r backend/requirements-dev.txt
python -m pip check
```

### Choisir une base de test

Utilisez une **base vide et distincte** sous PostgreSQL 16 avec pgvector. Les tests initialisent le schéma et exercent les migrations. Le compte de test doit pouvoir créer l’extension `vector` si elle n’est pas encore installée. Si vous avez déjà une base dédiée, définissez `DATABASE_URL` avec son adresse et passez à [l’isolation des fichiers](#isoler-les-fichiers-et-les-modèles).

Avec Docker, le bloc suivant crée un serveur PostgreSQL temporaire en mémoire, avec un mot de passe aléatoire et un port libre accessible uniquement depuis la machine de test. Il utilise la même image que [Docker Compose](../docker-compose.yml). Conservez ce terminal ouvert jusqu’à la fin des tests.

```bash
test_password=$(python -c 'import secrets; print(secrets.token_hex(24))')
test_db=$(POSTGRES_PASSWORD="$test_password" docker run --detach --rm \
  --publish 127.0.0.1::5432 --tmpfs /var/lib/postgresql/data:rw \
  --env POSTGRES_USER=public_ai_test --env POSTGRES_DB=public_ai_test \
  --env POSTGRES_PASSWORD pgvector/pgvector:1.0.0-pg16)
test_port=$(docker port "$test_db" 5432/tcp | cut -d: -f2)
export DATABASE_URL="postgresql://public_ai_test:$test_password@127.0.0.1:$test_port/public_ai_test"
docker exec "$test_db" pg_isready -h 127.0.0.1 -U public_ai_test
```

Le démarrage peut prendre quelques secondes. Répétez la dernière commande jusqu’à ce que PostgreSQL accepte les connexions. Si la création du conteneur échoue, corrigez l’erreur avant de poursuivre.

### Isoler les fichiers et les modèles

```bash
export OLLAMA_HOST="http://127.0.0.1:1"
export LOCAL_LEGAL_DATA="$(mktemp -d)"
export LOCAL_LEGAL_ROOT="$LOCAL_LEGAL_DATA/corpus"
mkdir -p "$LOCAL_LEGAL_ROOT"
```

Le port 1 simule un moteur indisponible. Les tests de rédaction et de contrôle utilisent des réponses simulées. Les répertoires temporaires évitent d’importer des données ou des comptes d’une installation existante.

## Vérifier les changements

```bash
ruff check backend deploy e2e demo
ruff format --check backend deploy e2e demo
ruff check --select E501,D,ANN --line-length 80 \
  backend/auth.py backend/credentials.py backend/directory{,_store}.py \
  backend/personal{,_store}.py demo/build.py
python -m pytest -ra
python -m unittest discover -s deploy
for file in backend/frontend/*.js demo/*.js; do node --check "$file"; done
node --test e2e/render.test.cjs
```

`pytest` cible [les tests du serveur](../backend/tests) par défaut. Si PostgreSQL est inaccessible en local, les tests qui en dépendent sont ignorés. Consultez le bilan des tests ignorés. Utilisez `CI=true python -m pytest -ra` pour faire échouer la suite si la base est absente. Les tests de [gestion de l’installation](../deploy) s’exécutent séparément avec `unittest`. Les [tests du rendu](../e2e/render.test.cjs) utilisent Node.js, sans serveur.

| Modification | Contrôle ciblé |
| --- | --- |
| Documentation, liens et liste des routes HTTP | `python -m pytest -q backend/tests/test_documentation.py` |
| Authentification, groupes et documents privés | `python -m pytest -q backend/tests/test_directory.py backend/tests/test_personal.py` |
| Démonstration GitHub Pages | Après installation de Chromium, `python demo/build.py` puis `python -m pytest -q demo/test_pages.py`. Voir le [guide de la démo](../demo/README.md). |
| Sources, rôles, sondes HTTP ou conversations | `python -m pytest -ra backend/tests/test_api.py backend/tests/test_conversations.py` |
| Envoi, réutilisation et suppression des pièces jointes | `python -m pytest -ra backend/tests/test_chat_attachments.py backend/tests/test_conversations.py` |
| Parcours et copie d’un site | `python -m pytest -ra backend/tests/test_sitecrawl.py backend/tests/test_siteindex.py backend/tests/test_sitesync.py backend/tests/test_sitesearch.py` |
| Génération, contrôle et corrections | `python -m pytest -ra backend/tests/test_model_calls.py backend/tests/test_verifier.py backend/tests/test_verifier_web.py` |
| Choix du modèle sur la machine | `python backend/hardware.py --json` puis `python backend/hardware.py --cpu-only --ram-limit-gib 12` |

### Interface sur ordinateur et mobile

Les [tests d’interface](../e2e/test_ui.py) utilisent Chromium et un serveur de test. Conservez les variables d’isolation ci-dessus et créez des clés éphémères pour ce serveur. Les commandes d’installation de Chromium peuvent nécessiter des dépendances système supplémentaires sous Linux.

```bash
python -m pip install --group browser
python -m playwright install chromium
export ORGANIZATION_NAME="Service documentaire"
export WATCH_MODE=polling
export E2E_URL="http://127.0.0.1:8765"
export LOCAL_LEGAL_ADMIN_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export LOCAL_LEGAL_USER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
```

Vérifiez que le port 8765 est libre. Le bloc suivant démarre le serveur isolé, attend la sonde de processus et arrête le serveur en fin de test. La sonde de disponibilité des modèles est volontairement dégradée dans cette configuration.

```bash
(
  set -e
  python -m uvicorn app:app --app-dir backend --host 127.0.0.1 --port 8765 &
  server=$!
  trap 'kill "$server" 2>/dev/null || true' EXIT
  curl --retry 20 --retry-connrefused --retry-delay 1 --max-time 3 --fail --silent --show-error "$E2E_URL/health"
  python -m pytest -ra e2e/test_ui.py
)
```

### Terminer la session de test

Si vous avez créé le conteneur temporaire ci-dessus, lancez `docker stop "$test_db"`. Docker supprime ce conteneur et sa base en mémoire. Le dossier indiqué par `LOCAL_LEGAL_DATA` reste sur disque. Supprimez-le quand vous n’en avez plus besoin, puis fermez le terminal pour écarter les variables de test.

## Mettre à jour les dépendances

Les versions du serveur sont fixées dans [requirements.txt](../backend/requirements.txt), les outils de contrôle dans [requirements-dev.txt](../backend/requirements-dev.txt) et Playwright dans [pyproject.toml](../pyproject.toml). [Dependabot](../.github/dependabot.yml) vérifie chaque semaine les dépendances Python, les images Docker, les services Compose et les actions GitHub.

1. Dans l’environnement isolé, installez aussi le groupe `browser` puis lancez `python -m pip list --outdated`. Distinguez les dépendances directes des paquets qu’elles installent.
2. Modifiez la version dans le fichier qui la définit. Réinstallez les dépendances, lancez `python -m pip check` et rejouez les tests. Après un changement de Playwright, réinstallez son navigateur Chromium.
3. Vérifiez la construction avec `docker compose build --pull backend` dans une copie de développement configurée. Pour un changement d’image PostgreSQL, conservez la même version majeure tant que la [migration des données](installation.md#5-sauvegarder-et-migrer) n’a pas été préparée et testée. Vérifiez aussi l’image utilisée par la CI.
4. Après validation, suivez la [mise à jour du serveur](installation.md#mettre-à-jour-une-installation). Le lanceur récupère les images et les modèles demandés par la configuration locale. Les modifications du dépôt doivent déjà se trouver sur le serveur.

## Suivre l’intégration continue

Le [workflow GitHub Actions](../.github/workflows/ci.yml) teste le serveur et PostgreSQL sous Linux, les lanceurs sous Linux, macOS et Windows, puis les profils Docker et le partage HTTPS sur Linux. Les tests d’interface couvrent le format ordinateur et le format mobile.

Le lancement manuel avec `inference` activé télécharge BGE-M3 et Ministral 3B sur une machine Linux éphémère. Il installe le service, le redémarre, lance le diagnostic et vérifie une réponse sur une pièce fictive. Prévoyez plusieurs gigaoctets de téléchargement. Sur Mac, la [recette avec les trois pièces fournies](../README.fr.md#recette-sur-mac) permet de contrôler le modèle installé, la recherche hybride et l’OCR.

## Avant un déploiement à plusieurs services

Comparez le modèle retenu et un modèle plus petit avec les mêmes questions. Incluez une question sans réponse dans les documents, des textes contradictoires, des tableaux et des annexes scannées. Relevez les sources attendues, les erreurs, le délai jusqu’au premier mot et la durée totale. Contrôlez séparément les droits de deux lecteurs de services différents et testez une restauration sur une instance isolée.

Les comptes e-mail et les groupes sont gérés localement. Les clés d’accès restent disponibles pour la reprise et les intégrations. Une intégration à un annuaire par OIDC, une purge planifiée des conversations et un suivi continu de la qualité par modèle restent des évolutions possibles. Tenez compte de ces limites avant de généraliser l’usage du service.

Pour une modification de l’interface ou de l’API, vérifiez les intitulés et rejouez les exemples avec des données fictives. Les [tests de documentation](../backend/tests/test_documentation.py) vérifient les liens internes et les ancres, compilent les exemples Python de l’API et comparent les routes des tableaux au schéma calculé par FastAPI. Ces contrôles s’exécutent hors ligne, sans publier de route OpenAPI. Gardez les fichiers `.env`, les journaux de recette, les sauvegardes et les données de test hors de Git.
