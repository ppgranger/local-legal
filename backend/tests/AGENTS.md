# Tests serveur et contrôle des accès

[Index des métiers](../../AGENTS.md) · [Serveur](../AGENTS.md) · [Interface de bout en bout](../../e2e/AGENTS.md)

Suivez la [préparation isolée](../../docs/developpement.md#préparer-un-environnement-isolé). La fixture `db_ready` de [conftest.py](conftest.py) ouvre un pool partagé et crée le schéma. Avec `CI=true`, une base indisponible fait échouer la suite. Exécutez les tests depuis la racine.

| Question | Fichier à lancer avec `python -m pytest -q` |
| --- | --- |
| Les rôles, groupes et sessions suivent-ils les changements du compte ? | [test_directory.py](test_directory.py) |
| Deux comptes peuvent-ils utiliser le même nom de fichier sans partager son contenu ? | [test_personal.py](test_personal.py) |
| Une pièce envoyée au modèle reste-t-elle liée au bon fil ? | [test_chat_attachments.py](test_chat_attachments.py) et [test_conversations.py](test_conversations.py) |
| Les erreurs, autorisations, origines et flux HTTP sont-ils corrects ? | [test_api.py](test_api.py) |
| Les exemples et les liens suivent-ils le contrat et les guides métier ? | [test_documentation.py](test_documentation.py) |

Utilisez deux clients distincts, des identifiants uniques et un nettoyage limité aux objets de l’essai. Vérifiez le contenu renvoyé et les effets persistants. Un contrôle de visibilité de bouton ne suffit pas pour garantir un refus de l’API. Simulez les modèles pour la reproductibilité, puis validez le parcours réel séparément.
