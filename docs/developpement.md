# Développer et tester Public AI

[Accueil](../README.md) · [Thésaurus des métiers](../AGENTS.md) · [Guide d’utilisation](../README.fr.md) · [Administration](administration.md) · [Installation](installation.md) · [API](api.md) · [Modèles](modeles.md)

L’installation standard passe par Docker Compose et les lanceurs de la racine. Cette page s’adresse aux personnes qui modifient le projet. Les commandes de développement utilisent un terminal Bash depuis la racine du dépôt.

## Où intervenir

| Sujet | Fichiers à consulter |
| --- | --- |
| Interface et rendu des références | [Structure HTML](../backend/frontend/index.html), [navigation](../backend/frontend/app.js), [modules de l’interface](../backend/frontend/AGENTS.md), [rendu](../backend/frontend/render.js), [styles](../backend/frontend/styles.css) |
| Serveur et sessions | [API FastAPI](../backend/app.py), [filtrage HTTP](../backend/http_middleware.py), [connexion](../backend/auth.py), [sessions](../backend/sessions.py), [mots de passe](../backend/credentials.py), [clés nominatives](../backend/accounts.py) |
| Comptes, groupes et journal | [Console](../backend/frontend/admin.js), [contrat des requêtes](../backend/directory.py), [transactions](../backend/directory_service.py), [calcul des droits](../backend/directory_store.py) |
| Documents personnels | [Interface](../backend/frontend/personal.js), [routes](../backend/personal.py), [quotas et copies](../backend/personal_library.py), [stockage](../backend/personal_store.py) |
| Application et démo | [Requêtes HTTP](../backend/frontend/api.js), [simulation locale](../demo/transport.js), [générateur](../demo/build.py), [tests de la démo](../demo/test_pages.py) |
| Bases et habilitations | [Routes](../backend/base_api.py), [registre et surveillance](../backend/catalog.py), [sélection autorisée](../backend/base_access.py), [planification](../backend/indexing_jobs.py) |
| Fichiers et reconnaissance de texte | [Accès au corpus](../backend/corpus.py), [extraction](../backend/extract.py), [surveillance](../backend/watcher.py) |
| Pièces jointes aux conversations | [Lecture et sélection des passages](../backend/attachments.py), [stockage par fil](../backend/conversations.py), [tests d’envoi et de réutilisation](../backend/tests/test_chat_attachments.py) |
| Sites publics | [Parcours](../backend/sitecrawl.py), [copie locale](../backend/siteindex.py), [classement des pages](../backend/sitesearch.py), [recherche ponctuelle par mots-clés](../backend/websearch.py) |
| Recherche et persistance | [Connexions](../backend/db.py), [schéma](../backend/database_schema.py), [reprise JSON](../backend/legacy_import.py), [indexation](../backend/indexer.py), [vecteurs](../backend/embeddings.py), [recherche hybride](../backend/rag.py), [historique](../backend/conversations.py) |
| Réponse et contrôle | [Requêtes](../backend/assistant.py), [construction du contexte](../backend/chat_prompt.py), [déroulement du tour](../backend/chat_flow.py), [sources](../backend/chat_sources.py), [vérification et corrections](../backend/verifier.py), [appels aux modèles locaux](../backend/runtime.py) |
| Installation et configuration | [Lanceur](../deploy/manage.py), [guide des modules](../deploy/AGENTS.md), [stockage](../deploy/storage.py), [profils matériels](../backend/hardware.py), [configuration du service](../backend/config.py), [services Docker](../docker-compose.yml) |

Le nom `affaires` désigne les bases documentaires dans le code, la base de données et l’API. Le serveur FastAPI expose les fichiers statiques et les routes HTTP sur la même origine. Le conteneur lance un seul processus pour partager en mémoire les sessions et les tâches de surveillance.

## Conception et style Python

Les décisions de conception se vérifient en suivant un changement concret. Ces points de contrôle s’appuient sur les cinq principes SOLID.

| Principe | Où le vérifier |
| --- | --- |
| Responsabilité unique | La route `personal.py` traite le dépôt HTTP. `personal_library.py` applique les quotas. `personal_store.py` écrit l’original et son texte. Une modification du quota ne doit pas changer la lecture du fichier. |
| Ouverture à l’extension | Le flux de réponse reçoit ses opérations de recherche et de rédaction. Un nouveau fournisseur doit pouvoir fournir des extraits conformes à [chat_types.py](../backend/chat_types.py) sans réécrire la boucle de contrôle. |
| Substitution | La [publication des pages](../backend/tests/test_site_publication.py) doit conserver la dernière copie complète quand la nouvelle collecte échoue. La même règle vaut avec un stockage de test et avec [PostgreSQL](../backend/tests/test_siteindex.py). |
| Séparation des interfaces | Dans `catalog.py`, le registre fournit les fiches et les extraits. L’observateur n’a besoin que de `register` et `unregister`. |
| Inversion des dépendances | `create_app` assemble le registre, le planificateur et les services. Le [test du flux](../backend/tests/test_chat_flow.py) remplace la recherche, la génération et le contrôle sans démarrer Ollama. |

Les [règles du dépôt](../pyproject.toml) reprennent des conventions du [guide Python de Google](https://google.github.io/styleguide/pyguide.html). Ruff formate à 80 colonnes, vérifie les imports, les annotations et la convention Google des docstrings. Le plafond de complexité cyclomatique de 10 par fonction est un choix du projet. Les noms des scénarios de test peuvent décrire le résultat attendu à la place d’une docstring. Ruff ne rend pas les annotations obligatoires dans les fichiers `test_*.py`.

La CI exécute mypy en mode strict sur le serveur, les lanceurs, les scripts de recette et le générateur de démo. Les scénarios de test sont exécutés séparément. La seconde commande mypy résout les imports des lanceurs depuis la racine du dépôt. Le serveur charge ses modules depuis `backend/`. Pour `pytesseract`, mypy examine les sources de la bibliothèque, qui ne fournit pas de déclarations de types complètes.

En revue, vérifiez aussi la clarté des noms, la pertinence des interfaces, le sens des annotations et les effets de bord. Décrivez dans les docstrings les contraintes que la signature ne précise pas. En cas de retrait de droits, vérifiez notamment la disparition du titre du fil avec une session déjà ouverte.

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
python -m mypy backend demo/build.py
python -m mypy --explicit-package-bases deploy e2e
python -m pytest -ra
python -m unittest discover -s deploy
for file in backend/frontend/*.js demo/*.js; do node --check "$file"; done
node --test e2e/*.test.cjs
```

`pytest` cible [les tests du serveur](../backend/tests) par défaut. Si PostgreSQL est inaccessible en local, les tests qui en dépendent sont ignorés. Consultez le bilan des tests ignorés. Utilisez `CI=true python -m pytest -ra` pour faire échouer la suite si la base est absente. Les tests de [gestion de l’installation](../deploy) s’exécutent séparément avec `unittest`. Les [tests du rendu](../e2e/render.test.cjs) et [du flux de réponse](../e2e/stream.test.cjs) utilisent Node.js, sans serveur.

| Modification | Contrôle ciblé |
| --- | --- |
| Dépendances au démarrage et injection dans le flux de réponse | `python -m pytest -q backend/tests/test_architecture.py backend/tests/test_chat_flow.py` |
| Documentation, liens et liste des routes HTTP | `python -m pytest -q backend/tests/test_documentation.py` |
| Authentification, groupes et documents privés | `python -m pytest -q backend/tests/test_directory.py backend/tests/test_personal.py` |
| Démonstration GitHub Pages | Après installation de Chromium, `python demo/build.py` puis `python -m pytest -q demo/test_pages.py`. Voir le [guide de la démo](../demo/README.md). |
| Sources, rôles, sondes HTTP ou conversations | `python -m pytest -ra backend/tests/test_api*.py backend/tests/test_sessions.py backend/tests/test_conversations.py` |
| Envoi, réutilisation et suppression des pièces jointes | `python -m pytest -ra backend/tests/test_chat_attachments.py backend/tests/test_conversations.py` |
| Parcours et copie d’un site | `python -m pytest -ra backend/tests/test_sitecrawl.py backend/tests/test_siteindex.py backend/tests/test_sitesync.py backend/tests/test_sitesearch.py` |
| Génération, contrôle et corrections | `python -m pytest -ra backend/tests/test_chat_flow.py backend/tests/test_model_calls.py backend/tests/test_verifier.py backend/tests/test_verifier_web.py` |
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
