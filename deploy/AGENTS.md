# Installation et exploitation

[Index des métiers](../AGENTS.md) · [Guide d’installation](../docs/installation.md) · [Recette](../e2e/AGENTS.md) · [Intégration continue](../.github/AGENTS.md)

## Trouver le bon module

Les lanceurs [Linux](../install.sh), [macOS](../install.command) et [Windows](../install.ps1) appellent [manage.py](manage.py). Ce point d’entrée analyse les options, prépare les dépendances de l’hôte et choisit l’opération. Les modules exécutés avant l’installation restent compatibles avec la bibliothèque standard de Python 3.9.

| Besoin | Module et responsabilité |
| --- | --- |
| Modifier le profil local, le partage réseau ou le choix de modèle | [planning.py](planning.py) combine les options avec les réglages existants et les capacités Docker. [hardware.py](../backend/hardware.py) mesure les ressources et dimensionne les modèles de rédaction et de contrôle. |
| Lire ou modifier les paramètres privés | [environment.py](environment.py) décode les valeurs, verrouille les opérations concurrentes et vérifie les fichiers avant chaque remplacement atomique. |
| Préparer les volumes | [storage.py](storage.py) choisit l’identité du conteneur et préserve les droits des dossiers existants. |
| Exécuter un programme sur l’hôte | [commands.py](commands.py) définit le contrat `Runner`. Injectez une doublure dans les tests qui vérifient les commandes lancées. |
| Dialoguer avec Docker et Ollama | [compose.py](compose.py) contrôle le moteur local, les montages, les modèles, les ports et les sondes HTTP ou HTTPS. |
| Installer, démarrer ou reprendre | [installation.py](installation.py) définit les opérations de démarrage et de reprise dans `Services`. Le contrat `Installer` ajoute le contrôle des montages et la préparation des modèles. |

Pour ajouter un réglage, suivez son trajet depuis [le modèle de configuration](../.env.example) jusqu’à [Compose](../docker-compose.yml) et au [serveur](../backend/config.py). Vérifiez aussi les variantes [AMD](amd.yml) et [NVIDIA](nvidia.yml). Pour le réseau, contrôlez la passerelle [Caddy](Caddyfile) en HTTPS et son arrêt au retour en mode local.

## Préserver une installation

1. Avant une mise à jour, suivez la [procédure de sauvegarde](../docs/installation.md#5-sauvegarder-et-migrer). Conservez le nom du projet Docker qui identifie le volume PostgreSQL.
2. Le lanceur écrit les paramètres candidats dans `.env.pending.tmp`. Après validation des services et des adresses, il remplace `.env`. Les fichiers de configuration et les sauvegardes restent privés.
3. En cas d’interruption, gardez le fichier en attente. Il peut contenir le seul mot de passe du volume déjà initialisé. Contrôlez les ports et relancez la commande avec ses options. En cas de conflit, vérifiez les deux fichiers avant toute reprise.
4. La reprise tente de rétablir les services précédemment actifs avec les images locales. Elle laisse les volumes intacts et évite de rouvrir une ancienne passerelle après modification du partage. La désinstallation conserve les données, les volumes, les certificats et les modèles.

## Vérifier depuis la racine

```bash
python -m unittest discover -s deploy
python deploy/manage.py plan --organization "Service documentaire"
python deploy/manage.py plan --lan 192.168.10.5 --model ministral-3:3b
```

`plan` simule la configuration sans enregistrer de fichier. Les tests couvrent les [commandes et profils](test_manage.py), les [interruptions](test_recovery.py), les [droits des dossiers](test_storage.py) et les [contrôles de recette](test_recette.py). Pour une modification de Compose, utilisez `docker compose --profile '*' config --quiet` dans une installation de test configurée afin d’éviter d’afficher les secrets.
