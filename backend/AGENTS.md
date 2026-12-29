# Serveur, données et modèle

[Thésaurus et métiers](../AGENTS.md) · [Interface](frontend/AGENTS.md) · [Tests](tests/AGENTS.md) · [API](../docs/api.md)

[app.py](app.py) assemble FastAPI, les routeurs, les ressources statiques et le cycle de vie. [db.py](db.py) ouvre le pool PostgreSQL, prépare pgvector et exécute les migrations avant le démarrage des observateurs. Les sessions et les files de traitement sont locales au processus. Le [conteneur](Dockerfile) lance un seul serveur.

## Comptes et droits

- [auth.py](auth.py) traite les sessions et contrôle les requêtes. [credentials.py](credentials.py) normalise le courriel et vérifie le mot de passe hors de la boucle réseau. [accounts.py](accounts.py) gère les anciennes clés sur disque.
- [directory.py](directory.py) valide les requêtes d’administration. [directory_store.py](directory_store.py) gère les liens entre comptes, groupes et bases et enregistre les opérations. Utilisez la même transaction pour un changement de droits et son journal.
- La sélection effective réunit les accès directs et ceux des groupes. Une liste vide ne donne aucun droit. La valeur interne `None` autorise toutes les bases. Préservez cette distinction lors d’une migration.
- Une vérification d’accès doit couvrir la liste, la lecture directe, les recherches, les originaux, les notes et les citations. Pour les clés et mots de passe, vérifiez aussi les erreurs de validation et les journaux.

## Conversations et pièces

[conversations.py](conversations.py) filtre par propriétaire et conserve une sélection immuable après le premier échange. [assistant.py](assistant.py) contrôle la sélection et la disponibilité avant de charger une pièce. L’identité provient de la session, jamais d’un champ fourni par le navigateur.

[personal.py](personal.py) réserve les originaux personnels à leur propriétaire. [personal_store.py](personal_store.py) gère les quotas et le stockage dans PostgreSQL. [attachments.py](attachments.py) extrait le texte et choisit les passages. Supprimer l’original personnel laisse le texte déjà copié dans un fil. Supprimer le fil retire ses copies. Évitez de verser une pièce personnelle dans l’index partagé.

## Fonds documentaires

[affaires.py](affaires.py) enregistre les bases. [corpus.py](corpus.py) contrôle les chemins et les imports. [watcher.py](watcher.py) détecte les changements. [indexer.py](indexer.py) orchestre [l’extraction](extract.py), [la préparation des passages](ingest.py) et [les vecteurs](embeddings.py). Le marqueur d’indexation doit refléter la version réellement traitée.

Pour une copie de site, suivez [le parcours](sitecrawl.py), [la persistance](siteindex.py) et [le classement](sitesearch.py). La [recherche Web ponctuelle](websearch.py) utilise uniquement les termes publics fournis à cette fin. Vérifiez séparément le comportement sans accès réseau.

## Réponses et sources

[rag.py](rag.py) combine recherche lexicale et vectorielle. [assistant.py](assistant.py) assemble le contexte, diffuse les événements NDJSON et enregistre le tour. [runtime.py](runtime.py) appelle Ollama. [verifier.py](verifier.py) évalue le texte et ses corrections. Les [fonctions de rendu](frontend/render.js) affichent les sources à partir des métadonnées. Préservez cet ordre et les identifiants, même si le modèle reformule une citation.

Pour modifier un flux, testez notamment l’absence de source, l’indisponibilité du moteur et la relecture depuis l’historique. Toute nouvelle route doit figurer dans le [contrat HTTP](../docs/api.md).
