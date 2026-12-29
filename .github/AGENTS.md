# Intégration continue et publication

[Index des métiers](../AGENTS.md) · [Tests de parcours](../e2e/AGENTS.md) · [Installation](../deploy/AGENTS.md)

## Intégration continue

Dans [ci.yml](workflows/ci.yml), choisissez la tâche correspondant au changement.

- `test` vérifie le serveur et PostgreSQL avec pgvector sous Linux. La matrice couvre Python 3.12, 3.14 et 3.15. Ruff contrôle le format, la complexité et le style. Le typage strict avec mypy et les contrôles JavaScript et Chromium s’exécutent sous 3.15.
- `installer` vérifie les lanceurs sur Linux, macOS et Windows. Sous Linux, il valide aussi les profils Compose et le certificat HTTPS.
- `inference` est une option du lancement manuel. Elle télécharge les modèles et vérifie une réponse sur un document fictif.

Reproduisez les contrôles concernés avec les [commandes de développement](../docs/developpement.md#vérifier-les-changements). Lors d’une mise à jour de dépendance, vérifiez les versions utilisées dans les tâches et la couverture de [Dependabot](dependabot.yml).

## GitHub Pages

Le [workflow Pages](workflows/pages.yml) publie la [démo autonome](../demo/). Depuis la racine, lancez `python demo/build.py` pour reproduire la génération. Modifiez le [générateur](../demo/build.py) ou les sources de l’interface, puis contrôlez les fichiers générés et les chemins relatifs sous le chemin du dépôt.

Seul le site statique généré est destiné à Pages. Vérifiez que le changement de profil et les droits simulés fonctionnent sans serveur. L’artefact ne doit embarquer ni backend, ni secrets, ni données réelles.
