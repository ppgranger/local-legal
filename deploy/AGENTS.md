# Installation et exploitation

[Index des métiers](../AGENTS.md) · [Guide d’installation](../docs/installation.md) · [Intégration continue](../.github/AGENTS.md)

## Points de modification

- [manage.py](manage.py) porte les commandes communes aux [lanceurs Linux](../install.sh), [macOS](../install.command) et [Windows](../install.ps1). Gardez la compatibilité des scripts hôtes avec Python 3.9. Pour un réglage, suivez son trajet depuis [le modèle de configuration](../.env.example) jusqu’à [Compose](../docker-compose.yml) et au [serveur](../backend/config.py).
- [storage.py](storage.py) prépare les montages et l’identité du conteneur. Préservez les droits des dossiers existants, les fichiers du service et l’identité du projet Compose qui détermine les volumes à retrouver.
- [Caddyfile](Caddyfile) configure le partage HTTPS sur le réseau local. Vérifiez aussi l’accès limité à la boucle locale en mode local. Les variantes [AMD](amd.yml) et [NVIDIA](nvidia.yml) complètent Compose.

## Vérifier depuis la racine

```bash
python -m unittest discover -s deploy
python deploy/manage.py plan --organization "Service documentaire"
```

`plan` simule la configuration. Les [tests de reprise](test_recovery.py) couvrent les interruptions et les [tests de stockage](test_storage.py) les droits sur les dossiers. Pour une modification de Compose, utilisez `docker compose --profile '*' config --quiet` dans une installation de test configurée afin d’éviter d’afficher les secrets.

Avant une mise à jour sur une installation existante, consultez la [procédure de sauvegarde](../docs/installation.md#5-sauvegarder-et-migrer). Gardez privés `.env`, `.env.pending.tmp` et les sauvegardes. Une désinstallation conserve les données, les volumes, les certificats et les modèles.
