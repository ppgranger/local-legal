# Documentation et formation

[Index des métiers](../AGENTS.md) · [Exemples](../examples/AGENTS.md) · [Interface](../backend/frontend/AGENTS.md)

- Orientez les agents vers [le guide d’utilisation](../README.fr.md), les responsables des droits vers [l’administration](administration.md) et la DSI vers [l’installation](installation.md).
- Consignez le format des requêtes, les conditions d’accès et les erreurs dans [l’API](api.md). Les tableaux des routes emploient `{id}` pour les segments variables. Les blocs Python doivent compiler.
- Décrivez le comportement réellement observé en français. Reprenez les libellés de l’interface et distinguez les autorisations liées au compte de celles des anciennes clés.
- Prenez les captures sur une instance isolée avec des identités en `example.test` et les documents fictifs. Laissez les champs secrets vides. Fournissez un texte alternatif et un lien relatif vers l’image.
- Vérifiez les liens avec `python -m pytest -q backend/tests/test_documentation.py`. Un nouveau guide métier doit revenir à l’index et être référencé depuis celui-ci.
