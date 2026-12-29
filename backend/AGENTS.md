# Serveur, données et modèle

[Thésaurus et métiers](../AGENTS.md) · [Interface](frontend/AGENTS.md) · [Tests](tests/AGENTS.md) · [API](../docs/api.md)

[app.py](app.py) assemble FastAPI, les routeurs, les ressources statiques et le cycle de vie. [db.py](db.py) ouvre le pool PostgreSQL, prépare pgvector et exécute les migrations avant le démarrage des observateurs. Le [schéma](database_schema.py) et la [reprise des fichiers JSON](legacy_import.py) ont chacun leur transaction. Chaque application possède ses [sessions](sessions.py) et son [planificateur](indexing_jobs.py). Les [sondes](health_api.py) distinguent le processus et sa disponibilité. Le [conteneur](Dockerfile) lance un seul serveur.

## Comptes et droits

- [auth.py](auth.py) traite la connexion. [http_middleware.py](http_middleware.py) contrôle les requêtes avant lecture de leur contenu. [credentials.py](credentials.py) normalise le courriel et vérifie le mot de passe hors de la boucle réseau. [accounts.py](accounts.py) gère les anciennes clés sur disque.
- [directory.py](directory.py) valide les requêtes d’administration. [directory_service.py](directory_service.py) vérifie le rôle avant chaque écriture et ouvre la transaction. [directory_store.py](directory_store.py) gère les liens entre comptes, groupes et bases et enregistre les opérations. Utilisez la même transaction pour un changement de droits et son journal.
- La sélection effective réunit les accès directs et ceux des groupes. Une liste vide ne donne aucun droit. La valeur interne `None` autorise toutes les bases. Préservez cette distinction lors d’une migration.
- Une vérification d’accès doit couvrir la liste, la lecture directe, les recherches, les originaux, les notes et les citations. Pour les clés et mots de passe, vérifiez aussi les erreurs de validation et les journaux.

## Conversations et pièces

[history_api.py](history_api.py) expose les fils. [conversations.py](conversations.py) filtre par propriétaire et conserve une sélection immuable après le premier échange. [base_access.py](base_access.py) applique les mêmes droits à la liste des fils, à leur réouverture et aux questions. L’identité provient de la session, jamais d’un champ fourni par le navigateur.

[personal.py](personal.py) réserve les originaux personnels à leur propriétaire. [personal_library.py](personal_library.py) vérifie le quota après acquisition du verrou sur le compte. [personal_store.py](personal_store.py) fournit les requêtes PostgreSQL. [attachments.py](attachments.py) extrait le texte et choisit les passages. Supprimer l’original personnel laisse le texte déjà copié dans un fil. Supprimer le fil retire ses copies. Évitez de verser une pièce personnelle dans l’index partagé.

## Fonds documentaires

[base_api.py](base_api.py) expose les bases. [catalog.py](catalog.py) réserve le nom et le dossier avant l’inscription par [affaires.py](affaires.py). [ingest.py](ingest.py) permet d’inscrire un dossier depuis le terminal. [corpus.py](corpus.py) contrôle les chemins et les imports. [watcher.py](watcher.py) détecte les changements. [indexer.py](indexer.py) orchestre [l’extraction](extract.py), [la préparation des passages](passages.py) et [les vecteurs](embeddings.py). Le marqueur d’indexation doit refléter la version réellement traitée.

Pour une copie de site, suivez [les adresses autorisées](site_urls.py), [le client HTTPS](site_http.py), [le parcours](sitecrawl.py), [la lecture HTML](site_html.py), [la publication](siteindex.py), [le stockage](site_store.py) et [le classement](sitesearch.py). La [recherche Web ponctuelle](websearch.py) utilise uniquement les termes publics fournis à cette fin. Vérifiez séparément le comportement sans accès réseau.

## Réponses et sources

[rag.py](rag.py) combine recherche lexicale et vectorielle. [assistant.py](assistant.py) adapte les requêtes HTTP et assemble les dépendances. [chat_flow.py](chat_flow.py) organise la recherche, la rédaction, le contrôle et l’enregistrement du tour. [chat_sources.py](chat_sources.py) prépare les sources. [chat_prompt.py](chat_prompt.py) répartit le budget de contexte. Les [types partagés](chat_types.py) définissent les données de passage entre ces étapes. [runtime.py](runtime.py) appelle Ollama. [verifier.py](verifier.py) évalue le texte et ses corrections. Les [fonctions de rendu](frontend/render.js) affichent les sources à partir des métadonnées. Préservez cet ordre et les identifiants, même si le modèle reformule une citation.

Pour modifier un flux, testez notamment l’absence de source, l’indisponibilité du moteur et la relecture depuis l’historique. Toute nouvelle route doit figurer dans le [contrat HTTP](../docs/api.md).
