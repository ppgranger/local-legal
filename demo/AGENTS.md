# Démonstration et médiation numérique

[Index des métiers](../AGENTS.md) · [Interface](../backend/frontend/AGENTS.md) · [Publication](../.github/AGENTS.md)

Le [générateur](build.py) copie une liste explicite de fichiers de l’interface et remplace le transport HTTP par [transport.js](transport.js). Il ajoute le [bandeau](toolbar.html) et les [parcours](tour.js). Les styles propres à la visite restent dans [demo.css](demo.css).

| Scénario à faire évoluer | Source |
| --- | --- |
| Profils, groupes et droits simulés | [directory.js](directory.js) |
| Catalogue, documents personnels et exemples de fichiers | [library.js](library.js) |
| Historique, réponses préparées et extraits | [chat.js](chat.js) |

Ne copiez aucun fichier de configuration local, identifiant réel ou document de service. Les exemples sont définis dans ce répertoire. Évitez les dépendances distantes, les appels d’API et les données persistantes. Les fichiers d’origine partagés avec le serveur restent dans [frontend](../backend/frontend/).

Suivez les [commandes de construction](README.md) et vérifiez [les parcours hors ligne](test_pages.py) sur mobile et ordinateur. Modifiez les sources puis reconstruisez. Le dossier généré `dist/` reste hors de Git.
