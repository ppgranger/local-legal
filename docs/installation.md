# Installer et administrer Public AI

[Accueil](../README.md) · [Guide d’utilisation](../README.fr.md) · [Modèles](modeles.md) · [API](api.md) · [Développement et tests](developpement.md)

Les agents accèdent à Public AI depuis leur navigateur. Le serveur héberge l’interface, les documents et les modèles. Les exemples utilisent le dossier `urbanisme` d’une mairie. Adaptez les chemins, le nom de l’organisme et l’adresse réseau à votre service.

[Première installation](#1-préparer-la-machine) · [Mise à jour](#mettre-à-jour-une-installation) · [Comptes](#comptes-et-groupes) · [Partage HTTPS](#3-partager-en-https) · [Reprise après interruption](#reprendre-une-installation-interrompue) · [Sauvegarde et migration](#5-sauvegarder-et-migrer)

## 1. Préparer la machine

Utilisez un compte dédié qui peut lire et écrire dans le projet et dans le dossier documentaire. Réservez le répertoire aux documents du service. Les clés générales permettent de consulter toutes les bases. Pour limiter chaque agent à son périmètre, créez un [compte nominatif et attribuez les groupes](administration.md#organiser-les-services) de son service. Réservez les clés nominatives aux intégrations techniques. Si les administrateurs des services doivent eux-mêmes être séparés, déployez des instances indépendantes avec des répertoires, noms de projet Compose, ports et secrets distincts.

Prévoyez au moins 8 Gio de RAM, un SSD et la place pour les images, les deux modèles, les originaux, l’index et les sauvegardes. Une petite machine CPU peut être lente. La première installation et les mises à jour nécessitent un accès aux dépôts logiciels, aux registres de conteneurs et à celui d’Ollama. Les commandes suivantes partent de la racine du projet.

| Système | Lanceur | Prérequis |
| --- | --- | --- |
| Linux | `./install.sh` | Python ≥ 3.9, Docker Engine avec Compose v2 récent et accès au démon. CPU, NVIDIA Container Toolkit ou GPU AMD compatible ROCm. |
| macOS | `./install.command` | Python ≥ 3.9, Docker Desktop et Ollama natif. Un double-clic lance `install` et conserve le partage réseau déjà configuré. |
| Windows | `.\install.ps1` | PowerShell 5.1 ou ultérieur, Python ≥ 3.9, Docker Desktop en mode conteneurs Linux avec WSL 2. GPU NVIDIA si pris en charge par WSL. |

Le lanceur exige Docker Engine 28 ou supérieur lors de l’installation et du démarrage, des conteneurs Linux et un contexte Docker local. Sur Mac et Windows, il peut lancer Docker Desktop si le moteur ne répond pas. Si l’accès au socket est refusé, ouvrez Terminal ou PowerShell avec le compte qui utilise Docker Desktop et vérifiez ses droits. Appliquez les conditions d’utilisation des outils et modèles retenus par votre organisme.

En l’absence des prérequis, l’option **`--with-prerequisites`** autorise le lanceur à compléter l’installation système. Elle utilise APT sur Debian et Ubuntu, Homebrew déjà installé sur Mac ou WinGet sur Windows. Sous Linux, elle peut ajouter le dépôt signé de Docker et démarrer son service. Sur Mac, elle peut mettre à jour et redémarrer Ollama géré par Homebrew. Sur Windows, terminez la configuration WSL 2, acceptez les éventuelles demandes de Docker Desktop et relancez PowerShell après tout redémarrage demandé. Les pilotes GPU restent du ressort de l’administrateur.

## 2. Installer en local

La simulation `plan` exige Python et ne lance aucune installation, même avec `--with-prerequisites`. Elle mesure la machine hôte sans contacter Docker. L’estimation de stockage couvre les modèles de réponse et de vérification. Prévoyez aussi la place du modèle d’indexation, des images et de vos données. L’installation vérifie la mémoire allouée à Docker sous Linux et Windows.

Sur les trois systèmes, **créez le dossier indiqué par `--corpus` avant l’installation**, ou omettez cette option pour utiliser `data/corpus` à la première installation. Pour simuler exactement les réglages choisis, passez aussi les options `--organization` et `--corpus` à `plan`.

**Linux (Debian ou Ubuntu)**

```bash
./install.sh plan
./install.sh install --with-prerequisites --organization "Service documentaire" --corpus /srv/mairie/documents
```

Si l’accès à Docker requiert des privilèges, ajoutez `--sudo-docker` aux commandes de gestion. Exécutez le lanceur sous le compte propriétaire des documents. Sur les autres distributions Linux, installez les prérequis vous-même et omettez `--with-prerequisites`.

Sous Linux, le conteneur utilise l’identité du compte qui lance l’installation. Si vous lancez le programme sous `root`, il reprend en priorité les identifiants non nuls déjà configurés, puis ceux du compte ayant demandé `sudo`. En l’absence des deux, il utilise le compte système `local-legal`. Seule l’option `--with-prerequisites` autorise sa création sans accès interactif. Les répertoires initiaux vides du projet appartenant à root peuvent être attribués à ce compte. Les fichiers, les dossiers déjà peuplés et les répertoires externes conservent leurs propriétaires. Si nécessaire, accordez au compte les droits de lecture, d’écriture et de traversée avant de relancer. La désinstallation conserve le compte.

**macOS**

```bash
./install.command plan
./install.command install --organization "Service documentaire" --corpus "$HOME/Documents/Mairie"
```

**Windows PowerShell**

```powershell
.\install.ps1 plan
.\install.ps1 install --with-prerequisites --organization "Service documentaire" --corpus "D:\Mairie\Documents"
```

Si Docker Desktop demande l’accès au dossier, autorisez le partage de ce répertoire avec le moteur Docker. Le lanceur teste l’écriture depuis le conteneur dans `/app/data` et `/documents`.

Le lanceur prépare un fichier privé `.env`, construit l’application, télécharge les modèles manquants et attend la disponibilité des services. Il conserve les clés existantes lors d’une nouvelle exécution. Le premier téléchargement peut prendre plusieurs dizaines de minutes. Après une coupure, suivez la [procédure de reprise](#reprendre-une-installation-interrompue). Une fois le serveur prêt, exécutez `status` puis `doctor` avec le même lanceur, puis [créez une base](#ajouter-une-base-en-tant-quadministrateur).

### Régler une installation existante

Utilisez les options du lanceur pour le nom de l’organisme, les ports, le dossier documentaire et le [choix du modèle](modeles.md). Pour les autres réglages, consultez [`.env.example`](../.env.example). Ajoutez ou modifiez chaque variable une seule fois dans le fichier `.env` existant. Ne le remplacez pas par le fichier d’exemple. Exécutez `plan` pour prévisualiser le dimensionnement, puis `install` pour appliquer les changements.

| Réglage | Effet |
|---|---|
| `MAX_UPLOAD_MB=50` | Taille limite en Mio par fichier importé, lu dans un dossier surveillé ou joint à une question. |
| `WATCH_POLL_INTERVAL=15` | Délai en secondes entre deux contrôles des dossiers par le serveur en conteneur. Les sites ont leur propre calendrier. |
| `MAX_HISTORY_MESSAGES=20` | Nombre maximal de messages précédents transmis au modèle, selon la place disponible. La valeur `0` les exclut sans effacer l’historique enregistré. |
| `NUM_CTX` | Laissez cette variable vide pour adapter le [contexte au matériel](modeles.md#dimensionner-le-contexte). Une valeur explicite doit être comprise entre 4 096 et 32 768 jetons. |
| `EMBED_BATCH_SIZE=32` et `EMBED_CONCURRENCY=1` | Le serveur envoie au plus 32 passages par lot et traite un lot à la fois pour chaque opération d’encodage. Si l’indexation manque de mémoire, commencez par réduire la taille des lots. |
| `VERIFY_ENABLED=true` | Active la vérification des réponses. Le modèle de rédaction assure ce contrôle sauf si vous précisez `VERIFY_MODEL`. |
| `VERIFY_MAX_REVISIONS=1` | Autorise une correction suivie d’un nouveau contrôle. Accepte de 0 à 3 corrections. Avec `0`, le contrôle initial reste actif si la vérification est activée. |

Dès que la recherche trouve une source ou que vous joignez un document lisible, le modèle rédige la réponse. Par défaut, un deuxième appel vérifie le texte. Si le vérificateur demande une correction, deux autres appels servent à réécrire puis à contrôler la réponse. Le texte s’affiche progressivement et peut encore changer jusqu’à la fin du contrôle. Sans source, le serveur envoie un message d’aide. Pour lire directement les passages d’une base, utilisez **Rechercher un extrait**.

### Isoler deux installations

Lors de la première installation, utilisez `--project-name` pour séparer les volumes Docker, notamment ceux de PostgreSQL. Choisissez un nom unique commençant par une lettre minuscule ou un chiffre et composé de minuscules, de chiffres, de tirets ou de traits de soulignement. La commande `plan` accepte la même option. Le lanceur conserve ce nom dans `COMPOSE_PROJECT_NAME`. Une installation existante garde son projet Docker.

Pour créer une instance pilote, partez d’une copie neuve du code, sans reprendre les fichiers `.env`, `.env.pending.tmp`, les certificats ou le répertoire `data` de la première instance. Préparez un nouveau dossier documentaire et choisissez un port libre. Le lanceur générera de nouvelles clés.

```bash
./install.sh install --project-name public-ai-pilote --port 8001 --corpus /srv/pilote/documents
```

Le pilote répond alors sur [http://127.0.0.1:8001](http://127.0.0.1:8001). Le nom Compose sépare les volumes gérés par Docker. Les dossiers montés depuis l’hôte restent ceux que vous avez choisis. Sur Mac, les instances utilisent le même service Ollama natif. Si vous activez le partage réseau, réservez aussi un port HTTPS distinct.

### Ajouter une base en tant qu’administrateur

1. Sur le serveur, ouvrez [Public AI](http://127.0.0.1:8000) en adaptant le port si nécessaire. Connectez-vous avec votre compte administrateur. Pour créer le premier compte, choisissez **Clé d’accès** et suivez le [guide des administrateurs](administration.md#créer-le-premier-compte-administrateur).
2. Ouvrez **Bases documentaires**, cliquez sur **Nouvelle base** et donnez un nom explicite à la base, par exemple « Urbanisme ».
3. Pour importer des pièces depuis le navigateur, gardez **Fichiers**, le choix par défaut. Pour surveiller un dossier existant, choisissez **Dossier serveur** et renseignez son chemin. Avec `/srv/mairie/documents` monté sous `/documents`, saisissez `urbanisme` pour associer `/srv/mairie/documents/urbanisme`. Utilisez des sous-dossiers distincts sans recouvrement. Le choix **Site internet** apparaît si les imports de sites sont activés.
4. Cliquez sur **Créer la base**. Avec **Fichiers**, sélectionnez les pièces dans la fenêtre qui s’ouvre puis cliquez sur **Importer**. Avec **Dossier serveur**, l’indexation démarre en arrière-plan.
5. Vérifiez l’état d’indexation dans **Documents**. Notez l’identifiant de la base pour attribuer les droits de consultation.

[<img src="screenshots/nouvelle-base.png" width="520" alt="Création de la base Urbanisme avec Fichiers sélectionné. Les autres choix sont Dossier serveur et Site internet.">](screenshots/nouvelle-base.png)

Ne diffusez ni le fichier `.env`, ni les sorties détaillées de `docker compose config` ou `docker inspect`, qui peuvent contenir les secrets. Public AI conserve les noms techniques des variables `LOCAL_LEGAL_*` afin de rester compatible avec les installations antérieures.

### Synchroniser les dossiers

Le serveur parcourt les sous-dossiers de chaque base de fichiers au démarrage puis surveille les changements. Il ignore les fichiers et dossiers cachés, les liens symboliques et la note de contexte `local-legal.md`. Il compare les chemins et dates de modification pour traiter les fichiers ajoutés ou modifiés et retirer de l’index ceux qui ont disparu.

Dans **Bases documentaires**, cliquez sur **Synchroniser** pour lancer ce contrôle immédiatement. **Documents** → **Actualiser** recharge la liste et l’état des fichiers. Si une copie a remplacé des fichiers en conservant leurs dates, utilisez [l’API d’administration](api.md#points-dentrée) avec `POST /affaires/{id}/rescan?force=true` pour relire tout le dossier.

**Avant de changer de dossier documentaire**, sauvegardez le service, arrêtez-le et copiez toute l’arborescence à son nouvel emplacement. Conservez les noms des sous-dossiers, y compris les répertoires `base-…` créés pour les imports et les sites. L’option `install --corpus` change le dossier monté sous `/documents` sans déplacer les fichiers. Vérifiez le contenu de chaque base et les droits des lecteurs avant de rouvrir l’accès.

### Indexer un site internet ou une rubrique

1. Avec le rôle **Administrateur**, ouvrez **Bases documentaires** → **Nouvelle base** → **Site internet**.
2. Saisissez un nom et une URL HTTPS publique. Pour tester l’indexation sur la [fiche de la Ville de Paris consacrée aux crèches](https://www.paris.fr/pages/petite-enfance-les-demarches-217), utilisez `https://www.paris.fr/pages/petite-enfance-les-demarches-217`. L’adresse `https://www.paris.fr/` étendrait le parcours à tout le site. Utilisez l’adresse finale, avec un nom de domaine public sur le port 443, sans identifiants, paramètres ni fragment (`#…`).
3. Cliquez sur **Créer la base**. Le compteur indique la progression du premier import. Tant que la synchronisation est en cours, la copie peut être partielle.
4. Dès que les premières pages apparaissent dans **Pages**, cliquez sur **Interroger** et laissez **Web** désactivé. Les réponses utilisent la copie locale. Ouvrez le titre cité pour consulter la page d’origine dans votre navigateur.

Le serveur découvre les pages HTML par les liens et les plans XML accessibles sur le même hôte sous le chemin choisi. Il suit les règles de `robots.txt`, `noindex` et `nofollow`. Une page privée, isolée sans lien ni plan de site, dépendante de JavaScript ou accessible uniquement par paramètres peut manquer. Les formulaires HTML et les PDF de pré-inscription détectés sont conservés sous forme de liens. Les fichiers proposés au téléchargement sur le site restent hors de l’index.

Une passe accepte jusqu’à 50 000 adresses de pages, 500 plans, 4 Mio par page, 8 Mio par plan et 8 Gio au total. Un dépassement interrompt la passe et signale une erreur. Dans ce cas, limitez la base à une rubrique.

**Synchronisation quotidienne**

Au démarrage, le serveur répare si nécessaire l’index à partir des copies locales, puis vérifie les échéances. Il traite les sites un par un et attend cinq minutes après chaque tour. Le serveur lance un parcours si le site n’a encore jamais été synchronisé entièrement ou si la dernière synchronisation complète remonte à au moins 24 h. Le dossier de la base doit rester accessible.

Après un échec, le serveur attend au moins une heure avant une nouvelle tentative automatique pour un site arrivé à échéance. Ce délai est conservé en mémoire et ne survit pas à un redémarrage. Un administrateur peut anticiper l’échéance avec **Synchroniser** si aucune opération n’est déjà en cours sur la base. Pendant une passe, le bouton est désactivé et une nouvelle demande par l’API reçoit le code HTTP 409.

À chaque passe, le serveur relit le site, compare les empreintes des pages et recalcule les vecteurs des pages nouvelles ou modifiées. Après le premier import complet, les modifications et suppressions sont publiées ensemble en fin de passe. Une erreur laisse la copie complète précédente et sa date intactes. Les pages du premier import déjà enregistrées sont réutilisées à la reprise.

Avec `WEB_SITES_ENABLED=false`, la copie existante reste interrogeable sans accès au site. La création de bases de sites, leur actualisation et la consultation directe depuis **Web** sont désactivées.

### Vérifier le rôle lecteur dans Chrome

Ouvrez une fenêtre de navigation privée pour conserver la session administrateur dans la fenêtre principale. Connectez-vous avec le compte e-mail d’un lecteur de test autorisé sur la nouvelle base. Vérifiez que le rôle **Lecteur** est affiché et que les commandes de création de bases et d’import dans les bases sont absentes. Le bouton **Joindre** et l’espace **Mes documents** restent disponibles.

Dans **Bases documentaires**, vérifiez les bases visibles, puis cliquez sur **Interroger**. Posez une question dont vous connaissez la réponse et ouvrez le document cité. Dans **État du serveur**, la mention « Disponible » confirme la présence du modèle concerné. Seule une question permet de vérifier la génération sur votre fonds. Sur Mac, vous pouvez suivre la [recette avec trois documents fictifs](../README.fr.md#recette-sur-mac).

### Joindre un document à une conversation

Les lecteurs et les administrateurs peuvent [analyser un document dans un fil](../README.fr.md#joindre-un-document-à-une-conversation), même sans base accessible. **Joindre** réserve la pièce à cette conversation. Pour partager un document avec les agents d’un service et le retrouver avec **Rechercher un extrait**, un administrateur doit l’importer dans une base.

Chaque question accepte **un seul fichier** au format PDF, DOCX, ODT, XLSX, CSV, TXT ou Markdown (`.md`). La taille maximale par défaut est de 50 Mio. Le texte extrait est limité à 2 millions de caractères, même si vous augmentez `MAX_UPLOAD_MB`. Au-delà, scindez le document. Un fichier vide, illisible ou sans texte exploitable est refusé. Le serveur tente une reconnaissance optique en français sur les pages PDF pauvres en texte.

Si le texte dépasse la capacité du modèle, un avertissement indique que la réponse repose sur une sélection de passages. Posez une question ciblée pour examiner une autre partie. Les réponses et les extraits peuvent contenir des informations sensibles de la pièce.

Lors de l’enregistrement de l’échange, **PostgreSQL conserve le texte extrait**, le nom, la taille et les repères de pages disponibles dans `conversation_attachments`. Les passages utilisés figurent aussi dans l’historique. Le serveur ne conserve pas le fichier original et n’ajoute pas son texte à l’index partagé. Gardez votre exemplaire pour vérifier les citations. L’export Markdown mentionne le nom de la pièce et les sources citées sans inclure le fichier original.

La réutilisation exige l’accès au même fil. Pour effacer les pièces enregistrées et les messages associés, supprimez la conversation dans l’historique. Les sauvegardes et exports antérieurs restent soumis à leur propre politique de conservation.

### Autoriser ou interdire la recherche Web

La recherche Web est disponible par défaut. L’agent choisit **Web** et valide une requête publique pour un seul envoi. Rappelez-lui de ne saisir aucune donnée confidentielle dans ce champ. La question privée, l’historique et les documents restent sur le serveur.

| Requête publique | Accès sortant | Réglages nécessaires |
|---|---|---|
| Mots-clés avec ou sans filtre `site:` | Requête publique envoyée uniquement à DuckDuckGo | `WEB_SEARCH_ENABLED=true` |
| Adresse HTTPS seule ou filtre isolé comme `site:example.org/demarches/` | Accès HTTPS direct au site public indiqué | `WEB_SEARCH_ENABLED=true` et `WEB_SITES_ENABLED=true` |

Pour les mots-clés, le serveur utilise les extraits de DuckDuckGo sans ouvrir les liens des résultats. En accès direct, il respecte `robots.txt` et parcourt jusqu’à 30 adresses du même hôte sous le chemin saisi, indépendamment de la question. Il privilégie les adresses de démarches sur les grands sites. La lecture ponctuelle est limitée à 15 secondes, 1 Mio par page et 8 Mio au total. Si elle est interrompue, le serveur peut utiliser les pages déjà lues. Il classe les extraits localement, sans créer de base ni basculer automatiquement vers un autre mode. L’historique conserve les extraits et leurs références.

En accès direct comme sur une copie locale, le serveur ajoute un bouton si les pages citées dans la réponse finale fournissent exactement un lien de formulaire admissible. Il peut s’agir d’un formulaire de réservation sur la page ou d’un PDF de pré-inscription du même site. Un clic ouvre la cible dans le navigateur. Le serveur ne soumet aucune demande.

Les synchronisations de sites peuvent contacter Internet même si aucun agent n’utilise **Web**. Dans `.env`, `WEB_SEARCH_ENABLED=false` bloque les recherches ponctuelles et laisse les synchronisations actives. `WEB_SITES_ENABLED=false` bloque les consultations directes, les imports et les synchronisations de sites. Pour limiter les recherches aux bases locales et aux pièces jointes, réglez les deux options sur `false` et relancez `install`. Ces réglages s’appliquent à l’interface et à l’API. Ils ne bloquent ni l’ouverture des liens par le navigateur ni les téléchargements de l’installateur.

### Comptes et groupes

L’annuaire est installé automatiquement au démarrage du serveur. Aucun compte de démonstration ni mot de passe par défaut n’est créé. Utilisez **Clé d’accès** avec `LOCAL_LEGAL_ADMIN_TOKEN`, puis [créez un compte avec le rôle administrateur](administration.md#créer-le-premier-compte-administrateur). Pour chaque service, définissez les bases autorisées dans **Administration → Groupes** et ajoutez les comptes des agents.

Les nouveaux lecteurs n’ont accès à aucune base par défaut. L’attribution de toutes les bases couvre les bases futures. Les droits d’un compte sont recalculés à chaque requête. [Testez-les avec deux profils](administration.md#vérification-avec-deux-profils) avant la mise en service.

Les comptes e-mail et les clés sont indépendants. Les anciennes clés conservent leurs droits et historiques. Après migration des usages de la clé générale de lecture, réglez `ALLOW_SHARED_READER=false` dans `.env` puis relancez `install`. Cette option bloque `LOCAL_LEGAL_USER_TOKEN` dans le navigateur et dans l’API. Elle laisse les clés nominatives et la clé d’administration actives. Les scripts utilisant encore la clé générale de lecture devront utiliser une clé nominative ou une instance d’essai distincte.

### Clés nominatives

Pour une intégration technique, créez une clé nominative dédiée. Utilisez un identifiant de 1 à 64 caractères composé de minuscules latines, de chiffres, de points, de tirets ou de traits de soulignement. La création et la rotation affichent la clé une seule fois. Remettez-la par un canal sécurisé. Le fichier `data/accounts.json` conserve les empreintes des clés nominatives et les droits. Les exemples ci-dessous sont des opérations distinctes sur un serveur démarré.

```bash
docker compose exec backend python accounts.py add alice --base 7ca3b510d298 --base f2a47d9e3b10
docker compose exec backend python accounts.py add sam --role admin
docker compose exec backend python accounts.py list
docker compose exec backend python accounts.py rotate alice
docker compose exec backend python accounts.py remove alice
```

Remplacez les identifiants de bases par ceux affichés dans le catalogue de l’administrateur. La commande vérifie leur format. Contrôlez ensuite avec la clé du lecteur qu’il retrouve les bonnes bases. L’option `--base` est réservée à la création d’un lecteur et peut être répétée. Une clé lecteur créée **sans** `--base` donne accès à toutes les bases présentes et futures. Avec cette option, seules les bases indiquées sont visibles dans le catalogue, les fichiers, les recherches et les réponses. Les administrateurs ont accès à toutes les bases.

La rotation et le retrait d’un compte invalident ses sessions dès la requête suivante, sans redémarrage. La rotation conserve l’historique et les droits. Pour changer le périmètre, retirez le compte et recréez-le avec une nouvelle clé. L’ancien historique reste en base, inaccessible au nouveau compte. Le retrait ne supprime pas les extraits déjà envoyés aux postes.

Une session navigateur expire après douze heures au maximum ou au redémarrage du serveur. Les comptes nominatifs retrouvent leur historique après reconnexion. Avec une clé générale, l’historique de l’interface dépend d’un cookie propre au navigateur. La déconnexion explicite efface cet identifiant. Les clients de l’API qui partagent la même clé générale en authentification Bearer partagent aussi leur historique.

Chaque conversation garde sa sélection de bases initiale. Changer la sélection ouvre un nouveau fil. Une conversation liée à une base retirée, inaccessible ou temporairement absente disparaît des listes et de l’API, titre inclus. Les échanges restent dans PostgreSQL. Si le dossier revient sous le même identifiant et que les droits le permettent, le fil redevient visible. Fixez une politique de conservation et de purge avec la DSI avant ouverture du service.

Les clés générales de `.env` restent valides après la création de comptes nominatifs. Gardez-les dans le coffre de la DSI. Pour les remplacer, utilisez des valeurs aléatoires d’au moins 32 caractères et relancez `install`. Le lanceur accepte les lettres latines ASCII, les chiffres et les caractères `.`, `_`, `-` et `~`. Les deux clés et le mot de passe PostgreSQL doivent être distincts. Pour le mot de passe, les mêmes caractères sont admis et le partage réseau impose au moins 16 caractères. Sur un volume existant, coordonnez tout changement de mot de passe avec la [base PostgreSQL](#5-sauvegarder-et-migrer).

## 3. Partager en HTTPS

Par défaut, l’interface et l’API écoutent sur la boucle locale de l’hôte. Pour ouvrir l’accès aux agents, réservez une IPv4 privée stable sur le serveur, dans les plages `10.0.0.0/8`, `172.16.0.0/12` ou `192.168.0.0/16`. Identifiez-la avec `ip -4 addr`, `ifconfig` ou `ipconfig`. Remplacez l’adresse d’exemple et configurez le filtrage réseau avant l’ouverture. Choisissez des ports libres compris entre 1 et 65 535.

```bash
./install.sh install --lan 192.168.10.24 --lan-port 8443
./install.sh status
```

| Destination | Accès |
| --- | --- |
| `http://127.0.0.1:8000` | Depuis le serveur. Le port se modifie avec `--port`. |
| `https://192.168.10.24:8443` | Depuis les postes autorisés, après approbation du certificat. Seul le port TCP choisi pour le LAN est partagé. |
| PostgreSQL sur 5432 | Interne au réseau Docker. |
| Ollama sur 11434 | Interne à Docker sur Linux et Windows. Sur Mac, contrôlez que l’instance native écoute uniquement sur la boucle locale. |

Caddy génère un certificat local et renouvelle les certificats du serveur. L’installateur exporte le certificat **public** de l’autorité dans `local-legal-ca.crt`. Faites contrôler son empreinte et distribuer la confiance par la DSI aux seuls postes gérés. Protégez le volume `caddy_data` qui contient la clé privée de cette autorité. Ne contournez pas l’avertissement de certificat du navigateur.

Le service marque automatiquement les cookies de session et d’identification du navigateur `Secure` en HTTPS. Le réglage `COOKIE_SECURE=true` impose ce marquage à toutes les connexions et peut empêcher la connexion locale en HTTP. Les sondes `/health` et `/health/ready` sont publiques sur les adresses publiées. La seconde indique notamment les noms des modèles et l’état des dépendances.

`status` teste HTTPS depuis la machine serveur. Confirmez l’accès depuis un poste du réseau autorisé, puis vérifiez qu’un poste hors périmètre est bloqué. Restreignez les sources au réseau des agents. Sur Linux, les règles créées par Docker peuvent contourner un filtrage UFW classique. Contrôlez les règles Docker ou filtrez aussi en amont. L’installateur ne modifie ni le pare-feu ni le routeur. Ne redirigez aucun port Internet.

Pour fermer le partage, exécutez `./install.sh install --local` puis `./install.sh status`. Pour couper immédiatement tout le service, utilisez `./install.sh stop`. L’absence de `--lan` sur une installation existante conserve le réglage précédent.

## 4. Exploiter le serveur

Remplacez `./install.sh` par le lanceur de votre système. La commande `./install.sh --help` (ou `-h`) affiche l’aide. Sans argument, le lanceur exécute `install`.

### Mettre à jour une installation

1. Prévoyez une interruption du service. [Sauvegardez les données et la configuration](#5-sauvegarder-et-migrer) avec la version en place. Conservez une copie de cette version pour pouvoir revenir en arrière.
2. Récupérez les changements du projet avec votre outil habituel. Les lanceurs utilisent les fichiers présents sur le serveur. Conservez le fichier privé `.env`, le dossier `data`, la racine documentaire et le nom du projet Docker Compose. Si ce nom dépend du dossier du projet, gardez le même nom de dossier.
3. Lancez `plan` et vérifiez les chemins, les adresses prévues et le choix des modèles. Choisissez `install` ou `update` dans le tableau ci-dessous. Les deux commandes reconstruisent le serveur et l’interface ensemble.
4. Après le démarrage, lancez `status` puis `doctor`. Actualisez la page, reconnectez-vous et contrôlez les [droits d’un lecteur](#vérifier-le-rôle-lecteur-dans-chrome). Vérifiez une réponse sur un document connu et ouvrez sa source. En cas d’interruption, consultez la [procédure de reprise](#reprendre-une-installation-interrompue).

| Système | Appliquer le code et les réglages | Actualiser aussi les images et les modèles | Contrôler le résultat |
| --- | --- | --- | --- |
| Linux | `./install.sh install` | `./install.sh update` | `./install.sh status` puis `./install.sh doctor` |
| macOS | `./install.command install` | `./install.command update` | `./install.command status` puis `./install.command doctor` |
| Windows PowerShell | `.\install.ps1 install` | `.\install.ps1 update` | `.\install.ps1 status` puis `.\install.ps1 doctor` |

La commande `update` récupère les images aux versions définies dans les fichiers Docker du projet et demande à Ollama d’actualiser les modèles sélectionnés. Consultez les [précautions de migration](#migrer-une-installation-antérieure) pour l’extension pgvector et le modèle d’indexation.

Sur Mac, `update` seul conserve la version du moteur Ollama natif. Si Homebrew gère ce moteur, `./install.command update --with-prerequisites` peut aussi le mettre à jour et le redémarrer. Cette interruption concerne toutes les applications qui utilisent le même service Ollama. Si vous avez installé l’application Ollama pour Mac, gérez sa version depuis cette application.

### Commandes de gestion

| Commande | Effet |
| --- | --- |
| `./install.sh plan` | Affiche le matériel, le dimensionnement, les chemins et les adresses prévus sans modifier l’installation. |
| `./install.sh install` | Installe ou reconstruit l’application à partir des fichiers locaux. Recalcule le profil matériel, applique les réglages, vérifie les dossiers, télécharge les modèles manquants et contrôle les services après leur démarrage. |
| `./install.sh start` | Démarre les services avec la configuration existante, sans reconstruire l’image ni télécharger les modèles. Les modifications du code nécessitent une reconstruction. |
| `./install.sh update` | Actualise les images Docker, y compris celle de Python, reconstruit l’application, met à jour les modèles configurés même s’ils sont déjà présents et contrôle les services. |
| `./install.sh status` | Liste les conteneurs et ports, vérifie la base, Ollama, les modèles et l’éventuel HTTPS. Le code de sortie est non nul en cas d’arrêt ou de dégradation. |
| `./install.sh doctor` | Contrôle en lecture seule de pgvector, présence de Tesseract français et Poppler, calcul d’un vecteur, courte génération sur un texte fictif et, si activée, vérification d’une réponse sourcée. Un verdict inattendu fait échouer le diagnostic même si le modèle répond. Nécessite le serveur démarré. |
| `./install.sh stop` | Arrête les conteneurs. Ollama natif sur Mac est indépendant. |
| `./install.sh install --model ministral-3:3b --gpu cpu` | Choisit un petit modèle et dimensionne pour le CPU. Sur Mac, Ollama natif gère lui-même l’accélération. |
| `./install.sh install --model auto --gpu auto` | Recalcule le choix du modèle et du contexte à partir du matériel. |
| `./install.sh uninstall` | Retire les conteneurs et leur réseau. Conserve les volumes, les clés, les documents et les modèles. |

Les options `--organization`, `--corpus`, `--port`, `--lan` ou `--local`, `--lan-port`, `--model` et `--gpu` s’utilisent avec `plan`, `install` et `update`. Les choix pour `--gpu` sont `auto`, `cpu`, `nvidia` et `amd`. Réservez `--project-name` à la simulation ou à la création d’une instance. Sous Linux, ajoutez `--sudo-docker` si nécessaire. L’option `--with-prerequisites` permet au lanceur de préparer les logiciels système lors de l’installation.

### Appliquer les changements sur Mac

1. Une fois les changements présents sur le Mac, ouvrez [actualiser-mac.command](../actualiser-mac.command) dans le Finder ou lancez `./actualiser-mac.command` dans Terminal. Le script exige une installation existante avec son fichier `.env`.
2. Le script exécute `./install.command install`. Il réutilise les modèles présents dans Ollama, télécharge ceux qui manquent et conserve le dossier documentaire, les comptes et les volumes. Une modification du modèle d’indexation ou de sa dimension entraîne la reconstruction de l’index.
3. Attendez la confirmation du démarrage, actualisez la page et reconnectez-vous si nécessaire. Le journal privé se trouve dans `test-results/actualiser-mac.log.*`. En cas de doute, lancez `./install.command status` puis `./install.command doctor`.

Pour tester la version en cours avec trois documents fictifs et quatre questions, utilisez [recette-mac.command](../recette-mac.command) après la reconstruction. Sur une installation existante, le script vérifie le statut et tente un démarrage si nécessaire. Il exécute `doctor` puis la recette, même si le diagnostic échoue. Il exige le dossier documentaire par défaut `data/corpus` et la vérification des réponses activée. Il crée ou réutilise une base de démonstration et la conserve pour la [vérification dans Chrome](../README.fr.md#recette-sur-mac). En l’absence de `.env`, il installe aussi le service en mode local. Le journal privé `test-results/recette-mac.log.*` contient les réponses de test.

Pour retirer les conteneurs sur Mac, [uninstall.command](../uninstall.command) exécute `./install.sh uninstall`. Les données persistantes, y compris les conversations et le texte de leurs pièces jointes, restent dans les volumes et dossiers du projet.

### Surveiller les services

Les services utilisent la politique Docker `unless-stopped`. Sur les postes de travail, activez le démarrage de Docker Desktop et, sur Mac, d’Ollama à l’ouverture de session. Pour une disponibilité permanente, privilégiez un serveur Linux dont Docker démarre au démarrage du système.

Sur Linux, la détection NVIDIA tient compte du runtime Docker. Vérifiez le pilote et le [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html) avant de forcer `--gpu nvidia`. Le profil AMD Linux utilise l’image ROCm et les périphériques `/dev/kfd` et `/dev/dri`. Vérifiez la compatibilité du GPU. En cas de doute, utilisez `--gpu cpu`. Les modèles Mistral 5 requièrent un choix explicite, une vérification de leur licence et Ollama 0.40.25 ou supérieur.

Les [deux sondes publiques](api.md#points-dentrée) acceptent `GET` et `HEAD`. Depuis le serveur, utilisez le port de l’installation, ici 8000.

```bash
curl --silent --show-error --head http://127.0.0.1:8000/health
curl --silent --show-error http://127.0.0.1:8000/health/ready
```

Le code 200 sur `/health` indique que le processus répond. Sur `/health/ready`, 200 confirme la disponibilité des dépendances et 503 signale un service dégradé. Vérifiez alors les champs `database`, `ollama`, `chat_installed`, `embed_installed` et `verify_installed` dans le JSON. La commande `doctor` complète ces contrôles par un essai réel des modèles.

Si le démarrage échoue, consultez `docker compose logs --tail 100 backend postgres` et, selon la plateforme, `docker compose logs --tail 100 ollama` ou le service natif. Sur Mac, vérifiez l’accès à `host.docker.internal:11434` depuis Docker Desktop. Évitez d’exposer Ollama sur toutes les interfaces pour corriger un problème de connectivité.

### Reprendre une installation interrompue

Le lanceur prépare les changements dans un fichier privé `.env.pending.tmp`. Il remplace `.env` après validation des conteneurs, du service et, le cas échéant, de la connexion HTTPS. Les commandes `install`, `update`, `start`, `stop` et `uninstall` s’excluent mutuellement. Le fichier de verrouillage `.env.lock.tmp` peut rester présent après la fin de l’opération. Le système libère le verrou lorsque le processus se termine. Les modifications manuelles faites avant le lancement font partie de la configuration de départ.

- Si la construction ou la bascule échoue, consultez le message d’erreur et lancez `status`. Le lanceur tente de réappliquer les paramètres précédents aux services qui tournaient déjà avec les images encore disponibles. Il évite de rouvrir une ancienne adresse réseau lors d’un changement de partage. Vérifiez les ports effectivement publiés.
- Après une coupure, conservez `.env.pending.tmp` privé. Il peut contenir le seul exemplaire du mot de passe ayant initialisé PostgreSQL. Relancez la commande `install` ou `update` avec les mêmes options, y compris le partage éventuel. Si la première installation a été interrompue avant la création de `.env`, reprenez avec `install`. Le lancement par `start` reste bloqué et `status` renvoie un code non nul tant que la reprise est en attente.
- Si un conflit est détecté, conservez les deux fichiers en lieu sûr et comparez les paramètres modifiés, notamment les identifiants de la base. Après avoir établi la configuration correcte dans `.env`, déplacez le fichier temporaire hors du projet dans un emplacement protégé, puis relancez l’installation.

Cette reprise ne restaure ni les images précédentes, ni les modèles, ni les données. Utilisez la sauvegarde de la version précédente pour une restauration complète.

## 5. Sauvegarder et migrer

Prévoyez une sauvegarde chiffrée hors du serveur, des contrôles d’accès et un essai de restauration isolé. Arrêtez les écritures pendant la sauvegarde. Conservez le dossier documentaire, `data` dont `accounts.json`, le fichier `.env`, la configuration et, en mode LAN, le volume sensible `caddy_data`. Pour PostgreSQL, créez un export logique dans un emplacement protégé hors du dépôt. Exemple pour un emplacement de sauvegarde déjà créé sous Linux ou macOS.

```bash
docker compose stop backend
docker compose exec -T postgres pg_dump -U local_legal -d local_legal -Fc > /sauvegardes/local-legal.dump
docker compose start backend
```

Sous Windows PowerShell, pour éviter de convertir un flux binaire en texte, utilisez `docker compose exec -T postgres pg_dump -U local_legal -d local_legal -Fc -f /tmp/local-legal.dump`, puis `docker compose cp postgres:/tmp/local-legal.dump D:\Sauvegardes\local-legal.dump`. Supprimez la copie temporaire après contrôle.

L’export complet de PostgreSQL inclut les comptes e-mail, les empreintes des mots de passe, les groupes, les droits, le journal, les originaux personnels et leur texte. Il contient aussi le catalogue, l’index, les copies de sites, les messages, les extraits et les pièces jointes des fils. Une copie des seuls dossiers partagés laisse donc de côté une partie importante des données.

Restaurez avec `pg_restore` dans une base de test vide équipée de pgvector. Rétablissez aussi les documents partagés et le fichier `data/accounts.json` des clés nominatives. Recréer les comptes à l’identique leur donnerait de nouveaux identifiants. Vérifiez les accès d’un lecteur, rouvrez une conversation avec son compte et téléchargez un original depuis **Mes documents**.

### Migrer une installation antérieure

Faites la sauvegarde avec l’ancienne version avant de changer de configuration. Gardez le même nom de projet Compose et le volume `pg_data` PostgreSQL 16. L’image n’initialise le mot de passe qu’à la création du volume. Indiquez la valeur existante de `POSTGRES_PASSWORD` dans `.env` si nécessaire.

Pour remplacer un ancien secret, utilisez `docker compose exec postgres psql -U local_legal -d local_legal`, puis `\password local_legal` et `\q`. Reportez le nouveau secret aléatoire dans `.env` en respectant les [caractères et longueurs acceptés](#clés-nominatives). Avant toute ouverture réseau, remplacez les secrets historiques faibles.

Vérifiez les points suivants avant de remettre le service à disposition.

- **Anciennes données JSON.** Au premier passage de la migration, le serveur tente d’importer `data/affaires.json`, `data/index_state/*.json` et `data/conversations/*.json` si la table de destination correspondante est vide. Placez les fichiers à restaurer avant le premier démarrage. Le serveur enregistre ce passage dans PostgreSQL et ne relit plus ces fichiers ensuite.
- **Historique.** Les conversations sans propriétaire gardent l’identifiant interne `legacy`. Les échanges antérieurs au verrouillage de la sélection de bases sont archivés avec `scope_verified=false`. L’API ne les restitue à aucun compte, même administrateur, car la dernière sélection connue ne garantit pas la provenance des messages précédents. Avant d’envisager une réattribution, vérifiez qui peut consulter ces échanges.
- **Chemins.** L’ancien montage du dossier personnel a été retiré. Les anciens chemins absolus situés hors de `/documents` deviennent inaccessibles. Rassemblez les pièces autorisées sous le dossier dédié, rattachez les sous-dossiers sous de nouveaux noms et contrôlez leur indexation avant toute suppression d’une ancienne base. Actualisez les droits des lecteurs restreints en fonction des nouveaux identifiants.
- **Sites.** Lors de la migration depuis les anciennes copies limitées à 30 pages, le serveur réinitialise leur date de synchronisation. Un parcours complet devient alors possible dès le démarrage si `WEB_SITES_ENABLED=true`. Pour éviter tout parcours automatique pendant un essai de restauration, réglez cette option sur `false` avant le démarrage.
- **Index.** Changer de modèle de réponse conserve l’index. Changer `EMBED_MODEL` ou `EMBED_DIM` déclenche une reconstruction intégrale au démarrage, tout comme la présence de vecteurs anciens dont le modèle est inconnu. La recherche peut rester partielle jusqu’à la fin du traitement. Le serveur compare le nom et la dimension du modèle, sans vérifier si ses poids ont changé sous le même nom.

Pour une base existante, la mise à jour de l’image PostgreSQL rend la nouvelle extension disponible sans modifier automatiquement la version installée dans la base. Vérifiez-la avec `SELECT extversion FROM pg_extension WHERE extname='vector';`. Après sauvegarde et essai de migration sur une copie de la base, appliquez si nécessaire `ALTER EXTENSION vector UPDATE;` lors d’une fenêtre de maintenance, puis redémarrez le serveur et contrôlez les résultats et le temps de recherche. Consultez les [notes de migration de pgvector](https://github.com/pgvector/pgvector#upgrading).

## Références techniques

- [Installation Docker sur Ubuntu](https://docs.docker.com/engine/install/ubuntu/) et [Debian](https://docs.docker.com/engine/install/debian/).
- [Publication de ports avec Docker](https://docs.docker.com/engine/network/port-publishing/) et [interaction avec le pare-feu](https://docs.docker.com/engine/network/packet-filtering-firewalls/).
- [Ollama dans Docker](https://docs.ollama.com/docker) et [configuration GPU Compose](https://docs.docker.com/compose/how-tos/gpu-support/).
- [Autorité locale de Caddy](https://caddyserver.com/docs/automatic-https#local-https).
