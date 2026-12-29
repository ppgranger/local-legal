# Public AI

**L’assistant documentaire libre du service public**

Public AI permet aux agents de retrouver un passage, de comparer des procédures et de préparer une réponse en citant les documents du service. L’application fonctionne dans un navigateur. Les documents, l’index, les conversations et les modèles sont hébergés sur le serveur de l’organisme.

**[Essayer la démo interactive](https://ppgranger.github.io/local-legal/)** · [Guide d’utilisation](README.fr.md) · [Comptes et groupes](docs/administration.md) · [Installation](docs/installation.md) · [Mise à jour](docs/installation.md#mettre-à-jour-une-installation) · [Modèles](docs/modeles.md) · [API](docs/api.md) · [Développement](docs/developpement.md) · [Thésaurus des métiers](AGENTS.md)

La [démo](demo/README.md) fonctionne dans le navigateur, sans installation ni modèle. Choisissez **Scénarios** pour essayer les documents privés, passer du profil d’un agent à celui d’une administratrice et observer les effets d’un changement de groupe. Les réponses sont préparées et les essais s’effacent au rechargement.

[![Public AI indique quand rendre les clés et affiche le passage de la page 2 du PDF qui précise le délai.](docs/screenshots/sources.png)](docs/screenshots/sources.png)

*Quand faut-il rendre les clés ? L’agent peut vérifier le délai dans l’extrait affiché ou ouvrir la [page 2 du PDF](examples/recette-salles/cles.pdf#page=2). Les captures « Paris · Démonstration » utilisent des documents fictifs.*

**Le serveur est déjà installé dans votre service ?** [Connectez-vous](README.fr.md#se-connecter) avec votre e-mail et votre mot de passe à l’adresse fournie par votre service informatique. Retrouvez vos conversations et vos [documents personnels](README.fr.md#mes-documents) sur vos appareils, ou [interrogez les bases de votre service](README.fr.md#interroger-une-base).

## Essayer Public AI

Sur la machine qui hébergera le service, prévoyez Python 3.9 ou plus récent, Docker avec Compose et au moins 8 Gio de mémoire. Sur Mac, installez aussi Ollama en natif. Le premier téléchargement des images et des modèles nécessite une connexion Internet. Pour une installation existante, suivez la [procédure de mise à jour](docs/installation.md#mettre-à-jour-une-installation).

Depuis la racine du projet, simulez l’installation pour voir le modèle proposé et l’espace nécessaire. Lancez ensuite l’installation et vérifiez le résultat.

| Système | Simulation | Installation | État du service |
| --- | --- | --- | --- |
| macOS | `./install.command plan` | `./install.command install` | `./install.command status` |
| Linux | `./install.sh plan` | `./install.sh install` | `./install.sh status` |
| Windows PowerShell | `.\install.ps1 plan` | `.\install.ps1 install` | `.\install.ps1 status` |

L’option `--with-prerequisites` aide à installer les prérequis sur les [systèmes pris en charge](docs/installation.md#1-préparer-la-machine). La commande `doctor` teste notamment le calcul d’un vecteur, la génération sur un texte fictif et le contrôle de la réponse si celui-ci est activé.

### Poser une première question

Sur le serveur, ouvrez [Public AI](http://127.0.0.1:8000). Pour la première connexion, choisissez **Clé d’accès** et utilisez `LOCAL_LEGAL_ADMIN_TOKEN` du fichier privé `.env`, sans les guillemets. Ouvrez ensuite **Administration → Nouvel utilisateur** pour [créer le premier compte administrateur](docs/administration.md#créer-le-premier-compte-administrateur).

Cliquez sur **Nouvelle conversation** → **Joindre** et choisissez [reservation_salles.md](examples/reservation_salles.md). Pour limiter la réponse à cette [pièce jointe](README.fr.md#joindre-un-document-à-une-conversation), vérifiez qu’aucune base n’est cochée et laissez **Web** désactivé.

[![Le règlement porte la mention « Ce fil uniquement ». Les boutons Joindre, Choisir les bases et Web se trouvent sous la question.](docs/screenshots/joindre.png)](docs/screenshots/joindre.png)

Envoyez cette question.

> Pour 65 personnes assises, quelle salle convient et quand faut-il déposer la demande ? Citez le document.

Dans ce règlement fictif, la salle des Tilleuls accueille 80 personnes assises et celle du Parc 45. L’association doit transmettre sa demande au moins 30 jours à l’avance. Dépliez les extraits sous la réponse et comparez-les à votre fichier. Pour vérifier que l’assistant réutilise la pièce, demandez ensuite « Qu’est-ce qui confirme la réservation ? ». Le règlement précise que seule la signature de la convention la confirme.

### Partager le document avec un service

Avec le rôle administrateur, ajoutez le fichier à une base documentaire pour que les agents autorisés puissent le consulter.

1. Ouvrez **Bases documentaires** → **Nouvelle base**. Nommez-la « Démonstration », gardez **Fichiers** sélectionné et cliquez sur **Créer la base**.
2. Dans la fenêtre d’import, choisissez le même fichier puis cliquez sur **Importer**. Dans **Documents**, vérifiez que le fichier est indiqué comme **Indexé**.
3. Cliquez sur **Interroger** et posez la question ci-dessus. Vous pouvez maintenant ouvrir l’original depuis les sources de la réponse.

Dans l’exemple ci-dessous, l’administrateur a regroupé le règlement et le PDF dans **Salles municipales**. Le tableau du matériel se trouve dans **Équipements**.

[![Les deux bases documentaires et leurs commandes Interroger, Documents, Contexte, Importer et Synchroniser.](docs/screenshots/bases.png)](docs/screenshots/bases.png)

Sur Mac, la [recette automatisée](README.fr.md#recette-sur-mac) vérifie également un tableau CSV et un PDF numérisé.

## Choisir les sources

| Besoin | Action | Fonctionnement |
| --- | --- | --- |
| Analyser un fichier dans une conversation | **Joindre** puis **Résumer** ou saisir une question | Un document par question, utilisable même sans base. Le serveur conserve le texte extrait dans le fil. |
| Importer des fichiers | **Nouvelle base** → **Fichiers** | Le serveur crée un dossier, puis ouvre la fenêtre d’import. |
| Suivre un répertoire existant | **Nouvelle base** → **Dossier serveur** | Saisissez un chemin relatif sous `/documents`. Les changements sont détectés automatiquement. |
| Interroger régulièrement un site public | **Nouvelle base** → **Site internet** | Le serveur indexe les pages HTML accessibles dans le périmètre choisi. Il tente une actualisation quotidienne. La fiche de la base indique la dernière réussite. |
| Ajouter des sources publiques à une question | **Web** → **Ajouter à cette question** | Une adresse HTTPS seule déclenche une lecture directe. Les mots-clés publics sont transmis à DuckDuckGo. |
| Lire les passages sans attendre la rédaction | **Rechercher un extrait** | La recherche porte sur les bases locales sélectionnées. |

Pour interroger une copie de site déjà indexée, sélectionnez sa base et laissez **Web** désactivé. La synchronisation quotidienne fonctionne indépendamment du bouton **Web**. Pour désactiver à la fois les recherches publiques et les imports de sites, réglez [les deux options Web](docs/installation.md#autoriser-ou-interdire-la-recherche-web) sur `false`. Les copies existantes restent consultables.

### Comprendre le délai et contrôler la réponse

La recherche locale combine les mots-clés, la proximité de sens et, pour les sites, les titres des pages. Si elle trouve des sources, le modèle local rédige une réponse, même pour une démarche simple. Par défaut, il la vérifie et peut la corriger puis la vérifier à nouveau. Le premier texte affiché peut donc encore changer. Si aucune source n’est trouvée, l’application le signale directement.

Le contrôle automatique ne garantit ni l’exactitude ni l’exhaustivité de la réponse. Avant toute décision, consultez les originaux et vérifiez les dates de validité. Pour comprendre les différentes étapes, consultez le [guide des temps de réponse](docs/modeles.md#comprendre-le-temps-de-réponse).

## Administrer une installation

Dans **Administration**, créez des comptes, gérez les groupes de chaque service et vérifiez l’origine des droits dans **Accès par base**. Le [guide illustré](docs/administration.md) couvre les changements de service, les mots de passe oubliés, les départs et le journal.

[![Annuaire fictif de Paris avec utilisateurs, groupes, accès par base et journal.](docs/screenshots/utilisateurs.png)](docs/screenshots/utilisateurs.png)

- Pour **mettre le serveur à jour**, [sauvegardez l’installation](docs/installation.md#5-sauvegarder-et-migrer), récupérez les fichiers du projet, puis suivez [les commandes de votre système](docs/installation.md#mettre-à-jour-une-installation). Le lanceur utilise le code présent sur disque. Après la reconstruction, lancez `status` puis `doctor` et reconnectez-vous.
- Pour **appliquer seulement les changements locaux**, utilisez `install` ou, sur Mac, [actualiser-mac.command](actualiser-mac.command). La commande `update` actualise également les images Docker et les modèles configurés. La commande `start` redémarre le service avec l’image existante.
- Pour **limiter les droits**, attribuez les bases aux [groupes](docs/administration.md#organiser-les-services). Les [clés d’intégration](docs/installation.md#clés-nominatives) ont leurs propres droits. Désactivez la clé de lecture générale avec `ALLOW_SHARED_READER=false` si elle n’est plus nécessaire.
- Pour **ouvrir le service à d’autres postes**, suivez la [procédure de partage en HTTPS](docs/installation.md#3-partager-en-https). Plusieurs services peuvent utiliser des [installations isolées](docs/installation.md#isoler-deux-installations).
- Pour **retrouver une conversation ou comprendre une erreur d’import**, consultez le [guide de dépannage](README.fr.md#résoudre-un-problème). Si tout le service est indisponible, [vérifiez les conteneurs et les journaux](docs/installation.md#surveiller-les-services).

## Architecture et licence

L’interface et l’API FastAPI sont livrées dans une seule image. PostgreSQL 16 héberge le texte et les vecteurs avec pgvector. Ollama exécute BGE-M3 pour la recherche et un modèle de la gamme Mistral pour la rédaction. Le nom historique `local-legal` subsiste dans certains noms de fichiers, variables et commandes pour préserver les installations existantes.

[Licence publique générale GNU Affero, version 3](LICENSE) · © 2026 ppgranger. Les modèles ont leurs propres conditions d’utilisation.
