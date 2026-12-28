# Choisir les modèles et comprendre les temps de réponse

[Accueil](../README.md) · [Guide d’utilisation](../README.fr.md) · [Administration](installation.md) · [API](api.md) · [Développement et tests](developpement.md)

Pour voir les modèles réellement utilisés, ouvrez **État du serveur**. La ligne **Réponses** indique le modèle de rédaction. **Indexation** désigne le modèle qui transforme les passages et les questions en vecteurs. **Vérification automatique** indique le modèle de contrôle ou sa désactivation.

**Modèle recommandé** indique le modèle adapté au matériel détecté. **Choix du modèle** précise si la sélection est automatique ou manuelle. Par exemple, un Mac Apple Silicon de 32 Gio peut afficher une recommandation pour Ministral 14B et continuer à utiliser `mistral-small3.2:latest` si ce modèle a été choisi manuellement. Une [mise à jour](installation.md#mettre-à-jour-une-installation) conserve ce choix.

Pour simuler une installation, lancez `./install.command plan` sur macOS, `./install.sh plan` sous Linux ou `.\install.ps1 plan` dans PowerShell sous Windows. La simulation affiche le matériel détecté, le modèle proposé et son poids. Elle ne télécharge rien. L’installation vérifie aussi la mémoire allouée à Docker lorsque le moteur d’IA fonctionne en conteneur.

## Comprendre le temps de réponse

Le délai avant les premiers mots dépend de la recherche, du chargement éventuel du modèle en mémoire et du volume de texte qu’il doit lire. Le temps total comprend aussi la rédaction, le contrôle et les corrections éventuelles. Le navigateur affiche le brouillon au fil de la rédaction. Une correction peut le remplacer en entier.

```mermaid
flowchart TD
    A["Question"] --> B["Lecture de la pièce et recherche dans les sources choisies"]
    B --> C{"Sources trouvées ?"}
    C -->|Non| D["Message d’aide"]
    C -->|Oui| E["Rédaction progressive"]
    E -->|Contrôle actif| F["Vérification des sources"]
    E -->|Contrôle désactivé| G["Réponse finale"]
    F -->|Correction demandée et autorisée| H["Révision"]
    H -->|Texte corrigé| F
    F -->|Fin du contrôle| G
```

Il n’y a pas de cache de réponses. La copie locale d’un site évite d’aller relire le site à chaque question. Même si une seule page suffit, toute réponse fondée sur des sources passe par le modèle, y compris pour une inscription en crèche ou la réservation d’une salle. **Rechercher un extrait** donne accès directement aux passages, sans rédaction.

Avec une [pièce jointe](../README.fr.md#joindre-un-document-à-une-conversation), le premier envoi comprend aussi le transfert et l’extraction du texte, avec reconnaissance optique si nécessaire. Les questions suivantes du même fil réutilisent le texte enregistré. Si le document est trop long pour le contexte disponible, le serveur combine des passages ciblés par la question et des extraits répartis dans le document. Il signale alors cette lecture partielle.

| Réglage | Appels de rédaction et de contrôle par réponse avec sources |
| --- | --- |
| `VERIFY_ENABLED=false` | 1 appel pour rédiger. Aucun verdict. |
| `VERIFY_ENABLED=true`, `VERIFY_MAX_REVISIONS=0` | 2 appels pour rédiger et vérifier, sans correction. |
| `VERIFY_ENABLED=true`, `VERIFY_MAX_REVISIONS=1` (par défaut) | 2 appels, ou 4 si le texte est corrigé puis vérifié à nouveau. |
| `VERIFY_MAX_REVISIONS=2` ou `3`, contrôle actif | Jusqu’à 6 ou 8 appels respectivement. |

Ces nombres supposent que les appels aboutissent. Ils excluent l’encodage de la question pour la recherche locale. Seul un verdict `REVISE` exploitable déclenche une correction dans la limite configurée. Un refus, un contrôle indisponible ou des réserves persistantes nécessitent une vérification par l’agent. L’[API de conversation](api.md#demander-une-réponse) décrit les événements émis à chaque étape.

Pour mesurer les délais, notez séparément le temps jusqu’au premier mot et jusqu’à la fin du contrôle. Comparez une première demande et une seconde dans un nouveau fil, sur les mêmes bases et avec le même réglage Web.

| Si l’attente se concentre sur… | Essai à faire |
| --- | --- |
| La recherche dans les documents | Essayez **Rechercher un extrait** avec les mêmes termes et les mêmes bases. Vérifiez le mode de recherche et l’état de l’indexation. |
| La première lecture d’un PDF | Reposez une question sur la même pièce dans le même fil. Le serveur réutilise le texte extrait, y compris celui des pages numérisées. |
| La rédaction | Comparez deux tailles de modèle sur les [mêmes documents et questions](../README.fr.md#recette-sur-mac), puis vérifiez les citations. |
| Les corrections | Pour mesurer leur coût, essayez `VERIFY_MAX_REVISIONS=0` sur une instance de test. Vous conservez le premier contrôle et voyez ses réserves sur le brouillon. |

## Choix automatique

Avec `CHAT_MODEL=auto`, le serveur choisit le dernier palier adapté de [Ministral 3](https://ollama.com/library/ministral-3/tags). Les poids de cette famille sont distribués sous [licence Apache 2.0](https://ollama.com/library/ministral-3). Sur un Mac Apple Silicon de 32 Gio, le modèle recommandé est le 14B en huit bits. Un choix manuel existant reste prioritaire. Les chiffres ci-dessous correspondent aux estimations du [catalogue embarqué](../backend/hardware.py).

| Identifiant Ollama | Téléchargement | RAM CPU | Mémoire unifiée Apple | VRAM dédiée |
|---|---:|---:|---:|---:|
| `ministral-3:3b` | 3 Go | 8 Gio | 8 Gio | 6 Gio |
| `ministral-3:8b` | 6 Go | 16 Gio | 16 Gio | 10 Gio |
| `ministral-3:14b` | 9,1 Go | 32 Gio | 24 Gio | 14 Gio |
| `ministral-3:14b-instruct-2512-q8_0` | 15 Go | 48 Gio | 32 Gio | 22 Gio |

Lisez une seule colonne mémoire selon le matériel. Dans tous les cas, prévoyez au moins 8 Gio de RAM système. Les seuils sont des estimations pour une génération à la fois. Ils tiennent compte de la place nécessaire au contexte. Le débit dépend aussi du processeur, des pilotes, des applications ouvertes et du nombre de requêtes. En dessous de 8 Gio ou si la mémoire est indéterminée, le serveur propose le 3B avec un avertissement.

- **Linux et Windows** — La détection utilise `nvidia-smi` pour NVIDIA. Sous Linux, elle détecte aussi les cartes AMD via le pilote DRM et l’accès à `/dev/kfd`. Vérifiez la compatibilité des pilotes et du moteur de conteneurs. Seule la plus grande carte détectée du type retenu est prise en compte. Sous 6 Gio de VRAM, le calcul se base sur la RAM.
- **macOS** — Ollama s’exécute sur le Mac. La mémoire unifiée des puces Apple n’est comptée qu’une fois. Un Mac Intel utilise le profil CPU.
- **Machine virtuelle** — Si le modèle choisi paraît trop petit, vérifiez la limite mémoire de Docker Desktop ou de WSL avant de forcer un modèle.

Ajoutez environ 1,2 Go pour [BGE-M3](https://ollama.com/library/bge-m3/tags), le modèle de recherche documentaire, puis l’espace des images Docker, des fichiers et de l’index. Changer uniquement le modèle de réponse conserve l’index. Changer le modèle de recherche ou sa dimension entraîne sa reconstruction.

## Changer de modèle

Prévisualisez le changement avec `plan`, puis appliquez-le avec `install`. Sous macOS, remplacez `./install.sh` par `./install.command`. Sous Windows, utilisez `.\install.ps1`. Pour essayer le 8B, exécutez les commandes suivantes.

```bash
./install.sh plan --model ministral-3:8b
./install.sh install --model ministral-3:8b
./install.sh status
./install.sh doctor
```

Pour revenir ensuite au dimensionnement automatique, lancez `./install.sh install --model auto` avec le lanceur de votre système. Pour conserver un ancien choix manuel, précisez plutôt son identifiant exact.

Le choix manuel reste actif jusqu’au prochain changement. En mode automatique, si le modèle recommandé manque, l’API cherche le premier modèle compatible déjà installé en parcourant les paliers du plus élevé au plus petit. À mémoire égale, elle privilégie Ministral 14B en huit bits puis Small 3.2. Elle signale un changement de modèle. Si aucun modèle ne convient, réexécutez l’installation pour télécharger le modèle recommandé. L’API ne télécharge pas de modèle au fil des questions.

## Modèles supplémentaires

Les poids locaux suivants sont accessibles par `--model`. Contrôlez les conditions d’utilisation et l’espace disponible avant leur déploiement. Les options de la gamme Mistral 5 requièrent un moteur récent, au minimum [Ollama 0.40.25](https://github.com/ollama/ollama/releases/tag/v0.40.25).

| Identifiant Ollama | Téléchargement | RAM CPU | Mémoire unifiée Apple | VRAM dédiée |
|---|---:|---:|---:|---:|
| [`mistral-small3.2:24b`](https://ollama.com/library/mistral-small3.2/tags) | 15 Go | 48 Gio | 32 Gio | 22 Gio |
| [`mistral-5-nano:95b-a7b`](https://ollama.com/library/mistral-5-nano/tags) | 53 à 54 Go | 96 Gio | 80 Gio | 64 Gio |
| [`mistral-medium-3.5:128b`](https://ollama.com/library/mistral-medium-3.5/tags) | 80 Go | 128 Gio | 128 Gio | 96 Gio |
| [`mistral-5-flash:422b-a24b`](https://ollama.com/library/mistral-5-flash/tags) | 232 à 234 Go | 320 Gio | 320 Gio | 256 Gio |

Mistral présente [Nano et Flash en préversion publique](https://docs.mistral.ai/resources/release-notes/2026-12-17-mistral-5-nano-and-flash-public-preview) sous licence Mistral Ecosystem Open Weight. [Small 3.2](https://docs.mistral.ai/fr/models/mistral-small-3-2-25-06) et [Medium 3.5](https://docs.mistral.ai/fr/models/mistral-medium-3-5-26-04) sont dépréciés au catalogue Mistral. Leurs poids locaux restent accessibles dans Ollama. Le choix automatique exclut les modèles en préversion et Medium 3.5. Le catalogue local refuse les identifiants cloud et les dépôts tiers.

## Contrôler les réponses et le traitement local

La génération et l’indexation utilisent Ollama en local. L’option **Web** ajoute une recherche publique pour un seul envoi, sur validation de l’agent. Avec des mots-clés, seuls les termes du champ public partent vers DuckDuckGo. Avec une adresse HTTPS seule ou `site:example.org` seul, le serveur consulte directement le site puis classe les extraits localement. La question privée reste sur le serveur. Consultez les [réglages de la recherche Web](installation.md#autoriser-ou-interdire-la-recherche-web).

Le serveur ajoute un [lien de formulaire](api.md#afficher-les-citations-et-les-formulaires) après les éventuelles corrections lorsqu’un seul lien admissible figure parmi les sources citées dans le texte final. L’adresse provient de la page indexée ou consultée directement.

Par défaut, le vérificateur utilise le modèle de réponse. Pour en choisir un autre, renseignez `VERIFY_MODEL` dans `.env`, puis exécutez `plan` et `install`. La simulation présente les deux contextes et le stockage supplémentaire. Un modèle de contrôle distinct utilise la plus petite des deux fenêtres disponibles. Les corrections restent confiées au modèle de rédaction. Avec `VERIFY_ENABLED=false`, l’installateur ignore le modèle de contrôle et le serveur ne demande aucun verdict.

Avant chaque envoi de contenu à Ollama, l’API consulte la liste des modèles. Elle bloque l’appel si le modèle manque, si le moteur le déclare distant ou si la liste est indisponible. Sur un index existant, la recherche peut alors utiliser le texte intégral de PostgreSQL. Aucun mode dégradé ne transmet de question à un autre fournisseur. La détection repose sur les informations fournies par le moteur. En conteneur, `OLLAMA_NO_CLOUD=1` est déjà configuré. Sur Mac, appliquez aussi cette option au [service Ollama natif](https://docs.ollama.com/faq), redémarrez-le et contrôlez ses réglages d’écoute et de sortie réseau.

## Dimensionner le contexte

Le moteur adapte le contexte entre 4 096 et 32 768 jetons. Les instructions, la question, les passages, les notes et les échanges précédents se partagent cet espace avec la réponse. Le serveur privilégie les sources et reprend jusqu’à 20 messages précédents par défaut, selon la place restante. `MAX_HISTORY_MESSAGES=0` exclut l’historique du texte envoyé au modèle et conserve les conversations enregistrées.

Dans la colonne de votre matériel, repérez la dernière ligne dont vous atteignez le seuil. Le [profil matériel](../backend/hardware.py) utilise cette fenêtre si votre machine dispose de la mémoire recommandée pour le modèle. Sinon, le serveur propose 4 096 jetons et affiche un avertissement.

| Contexte automatique | RAM en calcul CPU | Mémoire unifiée Apple | VRAM dédiée |
| ---: | ---: | ---: | ---: |
| 4 096 jetons | 8 Gio | 8 Gio | 6 Gio |
| 8 192 jetons | 16 Gio | 16 Gio | 10 Gio |
| 16 384 jetons | — | 32 Gio | 22 Gio |
| 32 768 jetons | — | 64 Gio | 48 Gio |

En cas de manque de mémoire, commencez par choisir un modèle plus petit. Vous pouvez aussi régler `NUM_CTX=4096` dans `.env` puis relancer l’installation. Une fenêtre réduite laisse moins de place aux extraits documentaires. Le serveur limite la génération à un quart de la fenêtre, avec un plafond de 2 048 jetons pour la rédaction.

## Diagnostic

Pour afficher le détail sans installer de dépendances, lancez `python3 backend/hardware.py --json`, ou `py -3 backend/hardware.py --json` sous Windows. L’option `--cpu-only` simule une machine sans GPU. L’option `--ram-limit-gib 12` simule un plafond de 12 Gio. Le script lit les variables d’environnement du processus. L’installateur transmet les mesures de l’hôte à l’API via `HARDWARE_RAM_GB`, `HARDWARE_VRAM_GB` et `HARDWARE_ACCELERATOR`. Réexécutez l’installation après tout changement de matériel.

Pour tester le service en fonctionnement, lancez `doctor` avec le lanceur de votre système. Pour comparer plusieurs configurations sur le même corpus, utilisez les [quatre questions de recette](../README.fr.md#recette-sur-mac) puis une question sans réponse dans les documents. Vérifiez les passages cités et refaites l’essai avec plusieurs agents connectés.
