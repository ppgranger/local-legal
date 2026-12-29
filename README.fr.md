# Utiliser Public AI

[Accueil du projet](README.md) · [Installer le serveur](docs/installation.md) · [Temps de réponse](docs/modeles.md#comprendre-le-temps-de-réponse) · [API](docs/api.md)

Pour essayer Public AI, téléchargez le [règlement fictif de réservation des salles](examples/reservation_salles.md). Vous pouvez le joindre à votre conversation pour un essai individuel ou l’importer dans une base pour le partager avec votre service.

| Votre besoin | Par où commencer |
| --- | --- |
| Retrouver un original personnel sur plusieurs appareils | [Mes documents](#mes-documents) avec un compte e-mail |
| Gérer les comptes et les habilitations | [Administration](docs/administration.md) avec le rôle administrateur |
| Analyser un fichier dans votre conversation | [Joindre un document](#joindre-un-document-à-une-conversation), même sans accès à une base |
| Répondre à partir des documents du service | [Interroger une ou plusieurs bases](#interroger-une-base) |
| Retrouver un passage sans attendre une réponse rédigée | [Rechercher un extrait](#retrouver-seulement-un-passage) |
| Rendre des documents consultables par les agents autorisés | [Créer et alimenter une base](#créer-et-alimenter-une-base) avec le rôle administrateur |
| Consulter une source publique | [Interroger une copie locale](#ajouter-un-site-internet-comme-base-documentaire) ou [lancer une recherche ponctuelle](#ajouter-des-sources-publiques-à-une-réponse) |

## Se connecter

Ouvrez l’adresse communiquée par votre service informatique. Sur la machine qui héberge l’installation, l’adresse par défaut est [http://127.0.0.1:8000](http://127.0.0.1:8000). Dans **E-mail**, saisissez votre adresse et votre mot de passe puis cliquez sur **Se connecter**. Si votre mot de passe est provisoire, remplacez-le par un mot de passe de 15 à 256 caractères, puis reconnectez-vous.

[![Connexion à Paris · Démonstration avec les onglets E-mail et Clé d’accès.](docs/screenshots/connexion.png)](docs/screenshots/connexion.png)

Votre nom et votre rôle apparaissent en bas du panneau latéral. Sur mobile, ouvrez le menu en haut à gauche. Cliquez sur votre nom pour changer votre mot de passe. En cas d’oubli, adressez-vous à votre administrateur.

| Rôle | Actions disponibles |
| --- | --- |
| **Lecteur** | Consulter les bases autorisées, lire les documents et les notes, rechercher des passages, joindre un fichier à une question et gérer ses conversations. |
| **Administrateur** | Accéder aux fonctions du lecteur, à toutes les bases partagées et à la [gestion des comptes et des groupes](docs/administration.md). Créer, alimenter, synchroniser ou retirer des bases et modifier leur contexte. |

Si votre service vous a fourni une clé, choisissez **Clé d’accès**. Les clés et les comptes e-mail conservent des historiques distincts. Pour installer le service, suivez la procédure de [création du premier compte](docs/administration.md#créer-le-premier-compte-administrateur).

## Mes documents

| Où placer le document ? | Qui peut y accéder ? | Que conserve Public AI ? |
| --- | --- | --- |
| **Mes documents → Importer** | Votre compte e-mail uniquement | L’original téléchargeable et son texte, réutilisables dans plusieurs conversations. |
| **Joindre** sous une question | Le titulaire de la conversation | Le texte de la pièce dans ce fil. Conservez votre original. |
| **Bases documentaires → Importer** | Les agents autorisés sur cette base | L’original partagé et les passages utilisés dans les recherches. L’import requiert le rôle administrateur. |

Ouvrez **Mes documents** et cliquez sur **Importer**. Vous pouvez choisir plusieurs fichiers. Recherchez un nom ou triez la liste, puis cliquez sur **Interroger**. Une nouvelle conversation s’ouvre sans base sélectionnée. Saisissez une question ou cliquez sur **Résumer**. À l’envoi, le fil reçoit une copie du texte. Vous pouvez aussi télécharger le fichier avec la flèche vers le bas.

[![Dans Mes documents, trois fichiers personnels avec les actions Interroger, Télécharger et Supprimer et l’espace disponible.](docs/screenshots/mes-documents.png)](docs/screenshots/mes-documents.png)

<details>
<summary>Voir Mes documents sur mobile</summary>

[<img src="docs/screenshots/mobile-docs.png" width="360" alt="La vue mobile propose Importer, un filtre par nom et les commandes de chaque fichier.">](docs/screenshots/mobile-docs.png)

</details>

La limite est de 200 documents et 500 Mio d’originaux par compte. Les [limites par fichier](#formats-et-limites) s’appliquent également. Deux fichiers de même nom sont refusés, même si seules les majuscules diffèrent.

**Supprimer l’original** avec la corbeille le retire de cet espace. Les textes déjà copiés dans vos conversations y restent. Pour retirer ces copies, supprimez aussi les fils concernés. Un administrateur gère les accès au service sans pouvoir ouvrir vos documents ou vos conversations depuis son propre compte.

## Joindre un document à une conversation

1. Ouvrez **Nouvelle conversation** ou reprenez un fil existant. Pour travailler sur la pièce seule, laissez **Web** désactivé et décochez les éventuelles bases sélectionnées avec le bouton de dossier sous la question. Pour la comparer à une procédure interne, cochez la base correspondante et cliquez sur **Appliquer**. **Changer les bases d’un fil existant ouvre une nouvelle conversation sans ses pièces.**
2. Cliquez sur **Joindre** (le trombone sur mobile) ou déposez un seul fichier sur le champ de saisie. Pour essayer, utilisez [reservation_salles.md](examples/reservation_salles.md). Vérifiez son nom et la mention **Ce fil uniquement**. Le transfert commence à l’envoi de la question.
3. Si le champ est vide, **Résumer** prépare une demande de synthèse que vous pouvez modifier. Sinon, saisissez directement votre question. Cliquez sur **Envoyer**.
4. Après la réponse, la pièce reste sélectionnée. La croix la retire de la prochaine question. Cliquez à nouveau sur **Joindre** pour la remplacer ou sur son nom dans un message du même fil pour la réutiliser.

[![Le règlement est prêt à être envoyé. Le bouton Résumer et la croix de retrait figurent à droite du nom du fichier.](docs/screenshots/piece-jointe.png)](docs/screenshots/piece-jointe.png)

<details>
<summary>Voir où joindre un fichier sur mobile</summary>

Le trombone se trouve en bas à gauche du champ de saisie. La flèche bleue à droite envoie la question avec la pièce jointe.

[<img src="docs/screenshots/mobile.png" width="360" alt="Sur mobile, le règlement joint apparaît au-dessus de la question sur la capacité de la salle.">](docs/screenshots/mobile.png)

</details>

Le serveur accepte les [mêmes formats que pour les imports](#formats-et-limites), jusqu’à 50 Mio par défaut et deux millions de caractères extraits. Un avertissement signale quand le modèle ne reçoit qu’une partie du document. Vous pouvez alors cibler une rubrique ou une page du PDF en demandant par exemple « Quelles échéances figurent à la page 12 ? ».

Le serveur conserve le nom, la taille et le texte extrait dans la conversation. Gardez votre fichier original pour pouvoir le rouvrir. Retirer la pièce avec la croix laisse les échanges précédents dans l’historique. Pour repartir sans ces échanges, choisissez **Nouvelle conversation**. [Supprimer le fil](#retrouver-et-partager-une-réponse) efface aussi ses pièces.

## Interroger une base

1. Dans **Bases documentaires**, cliquez sur **Interroger** à côté de la base voulue. Cette action ouvre une nouvelle conversation avec cette seule base. Le bouton **Nouvelle conversation** du panneau latéral conserve, lui, la sélection en cours.
2. Pour croiser plusieurs bases, cliquez sur le bouton de dossier sous la question, cochez les bases, puis choisissez **Appliquer**. Vous pouvez en sélectionner jusqu’à 100. Changer la sélection ouvre un nouveau fil et conserve la question en cours de saisie.
3. Précisez le sujet, la période et le résultat attendu en 4 000 caractères maximum. Les boutons **Synthétiser un dossier**, **Comparer des textes** et **Identifier les échéances** insèrent une formulation que vous pouvez modifier avant l’envoi.
4. Cliquez sur **Envoyer**. Quand la fenêtre dépasse 800 pixels de largeur, **Entrée** envoie aussi la question et **Maj + Entrée** insère une ligne. Jusqu’à 800 pixels inclus, **Entrée** insère une ligne.
5. Le texte apparaît pendant la rédaction. Attendez la fin du contrôle avant de copier la réponse. **Arrêter** interrompt la demande et peut laisser un brouillon incomplet à l’écran. **Reprendre la question** remet le texte dans le champ de saisie. Vérifiez la pièce sélectionnée et ajoutez de nouveau la recherche Web si nécessaire avant de renvoyer.

Pour une relance, rappelez le nom du dossier et les références utiles. Le serveur recherche les passages à partir de la nouvelle question. Le modèle reçoit aussi les échanges récents dans la limite de la place disponible.

### Exemple avec un règlement municipal fictif

Joignez [reservation_salles.md](examples/reservation_salles.md) ou sélectionnez la base où vous l’avez [importé](#créer-et-alimenter-une-base). Posez la question suivante, puis comparez les extraits au tableau.

> Une association prévoit 65 participants assis. Quelle salle convient, quand déposer le dossier et quelles pièces joindre ?

| Point à vérifier | Contenu du règlement | Rubrique |
| --- | --- | --- |
| Choix de la salle | Les Tilleuls accueillent 80 personnes assises. La salle du Parc en accueille 45. | Capacité des salles |
| Délai et destinataire | L’association adresse son dossier au service Vie associative au moins 30 jours avant la manifestation. | Dépôt de la demande |
| Pièces | Formulaire signé, attestation d’assurance en cours de validité et estimation du nombre de participants. | Dépôt de la demande |
| Confirmation | La signature de la convention confirme la réservation. L’accusé de réception intervient sous cinq jours ouvrés. | Examen |

Vérifiez aussi les conditions ajoutées par l’assistant. Le règlement prévoit un accusé de réception sous cinq jours ouvrés. Il ne dit pas que l’association doit attendre cet accusé pour signer la convention. Même si la réponse porte la mention **Contrôle automatique effectué**, écartez cette condition si elle apparaît.

Essayez aussi « Quel est le montant de la caution ? ». Ce règlement ne donne aucun montant. Une réponse qui annonce une somme ne serait donc pas justifiée par cette pièce.

### Lire les sources et le contrôle

Dépliez les **extraits en référence** sous la réponse. Pour un fichier d’une base, cliquez sur son nom. Le navigateur tente d’ouvrir les PDF à la page indiquée et télécharge les autres formats. Pour une source marquée **Pièce jointe**, ouvrez votre copie du fichier. Vérifiez visuellement les dates, les montants et les tableaux provenant d’un scan.

Les pages d’une base portent la mention **Copie locale**. Les recherches ponctuelles figurent dans **résultats Web**, avec la mention **Lecture directe du site** ou **DuckDuckGo · Extrait de recherche**. Le titre ouvre la page publique. Dans l’historique, les extraits restent ceux de la recherche initiale, même si la page ou le fichier a changé depuis.

| Indication affichée | Ce qu’elle signifie |
| --- | --- |
| **Contrôle automatique effectué** | Le vérificateur a accepté la réponse au regard des extraits transmis. Il n’a pas relu l’intégralité du fonds. |
| **après révision** | Une correction a remplacé le premier texte et le système a relancé le contrôle. |
| **Réponse à vérifier** | Le contrôle n’a pas validé la réponse. Consultez les réserves et les sources avant de l’utiliser. |
| **Extraits vérifiés dans la source** | Cette mention peut subsister dans l’historique d’une ancienne version. Les nouvelles réponses avec sources passent par le modèle. |

Si la vérification est désactivée, aucune mention de contrôle n’apparaît. Une réponse approuvée peut rester incomplète. Pour une décision individuelle, faites valider les éléments par le service compétent.

**Exemple de réponse à vérifier.** Dans le [tableau des équipements](examples/recette-salles/equipement.csv), la ligne « Tilleuls » indique trois micros. Pour le vidéoprojecteur et la boucle auditive, « Oui » confirme leur présence sans préciser les quantités. Si le nombre d’appareils est important pour votre événement, demandez-le au gestionnaire de la salle.

[![Le contrôle signale que le nombre de vidéoprojecteurs annoncé dans la réponse n’est pas justifié. L’extrait du tableau permet de le vérifier.](docs/screenshots/verification.png)](docs/screenshots/verification.png)

### Retrouver seulement un passage

Dans **Rechercher un extrait**, sélectionnez les bases, saisissez quelques mots ou une question, puis cliquez sur **Rechercher**. Cette vue affiche jusqu’à 12 passages des bases sélectionnées. Elle permet de retrouver une référence comme `LILAS-742` dans les [pièces de recette](#recette-sur-mac). Les pièces jointes à un fil restent en dehors de cette recherche.

[![La recherche « Nombre de micros et vidéoprojecteur » dans la base Équipements affiche directement les lignes Tilleuls et Parc du fichier CSV.](docs/screenshots/recherche.png)](docs/screenshots/recherche.png)

Le bouton **Conversation** ramène à la rédaction. Les deux vues partagent la sélection de bases. Si vous la modifiez pendant la recherche, retrouvez votre ancien fil dans **Historique**.

La **Recherche hybride locale** associe sens et mots-clés. Si le calcul du vecteur de la question échoue, la **Recherche locale par mots-clés** peut encore retrouver les passages déjà indexés. Dans ce cas, privilégiez les termes précis du document.

## Créer et alimenter une base

Avec un compte administrateur, ouvrez **Bases documentaires** → **Nouvelle base**. Donnez un nom explicite à la base, choisissez son origine, puis cliquez sur **Créer la base**.

| Origine | À renseigner | Après la création |
| --- | --- | --- |
| **Fichiers** | Le nom de la base suffit. | La fenêtre d’import s’ouvre. Choisissez un ou plusieurs documents, vérifiez la destination et cliquez sur **Importer**. |
| **Dossier serveur** | Le chemin existant sous `/documents`, par exemple `urbanisme`. Il est obligatoire. | Le serveur indexe les fichiers et surveille les changements. |
| **Site internet** | L’adresse HTTPS publique finale du site ou d’une rubrique. Cette option dépend des réglages du serveur. | Le serveur parcourt les pages accessibles et affiche l’avancement. |

Pour importer le règlement de démonstration, choisissez **Fichiers**, puis [reservation_salles.md](examples/reservation_salles.md). Pour ajouter ensuite des pièces, cliquez sur **Importer** dans la fiche de la base. Vérifiez la **Base de destination** avant l’envoi. Tous les agents autorisés à consulter cette base pourront télécharger les originaux.

Le serveur traite chaque fichier séparément et refuse les doublons de nom. Si une partie de l’envoi échoue, seuls les fichiers refusés restent dans la liste d’import. Corrigez les erreurs indiquées avant de réessayer.

Si l’installation associe `/srv/mairie/documents` à `/documents`, saisissez `urbanisme` pour ouvrir `/srv/mairie/documents/urbanisme`. Utilisez `.` pour consacrer toute la racine à une seule base. Deux bases ne peuvent pas partager un dossier ni être imbriquées.

### Vérifier l’indexation

L’accusé de réception confirme le transfert. Attendez la fin de l’indexation pour interroger le contenu.

1. Dans **Documents**, filtrez par nom et cliquez sur **Actualiser** pour relire la liste. La mention **Indexé** indique que la version courante est disponible pour la recherche.
2. Si un fichier reste **Non indexé**, vérifiez son [format et sa taille](#formats-et-limites) et la lisibilité du texte. Dans la fiche de la base, cliquez sur **Synchroniser** pour relancer le traitement des fichiers nouveaux, modifiés ou en échec.
3. Contrôlez un passage connu dans **Rechercher un extrait**. Pour vérifier les droits, ouvrez une fenêtre de navigation privée avec un compte lecteur autorisé sur la base. **Nouvelle base** et **Importer** doivent être absents.

[<img src="docs/screenshots/documents.png" width="744" alt="Dans Salles municipales, les fichiers cles.pdf et reservation_salles.md portent tous deux la mention Indexé.">](docs/screenshots/documents.png)

### Formats et limites

La taille maximale par défaut est de 50 Mio par fichier, affichée « 50 Mo » dans l’interface. L’administrateur peut la régler avec `MAX_UPLOAD_MB`. Pour les imports et les pièces jointes, le nom complet avec extension est limité à 240 octets en UTF-8. Évitez les noms commençant par `.` ou `~$`, les barres obliques et les deux-points. Le nom `local-legal.md` est réservé à la note de contexte.

| Format | Contenu indexé |
| --- | --- |
| PDF | Texte par page. Le serveur tente une reconnaissance optique en français sur chaque page contenant moins de 40 caractères de texte après retrait des espaces de début et de fin. |
| DOCX et ODT | Paragraphes et tableaux du corps des documents Word. Paragraphes et titres des documents ODT. |
| XLSX | Valeurs enregistrées des feuilles visibles. Les formules ne sont pas recalculées. |
| CSV, TXT et Markdown | Texte UTF-8 ou, à défaut, Windows-1252. |

Pour les documents DOCX, ODT et XLSX, le contenu décompressé est limité à 128 Mio. Une feuille XLSX dont les dimensions déclarées dépassent deux millions de cellules est refusée.

### Note de contexte et retrait

Dans **Contexte**, indiquez le périmètre de la base et les sigles du service, puis cliquez sur **Enregistrer**. Placez les précisions essentielles au début de la note. Le serveur transmet au modèle au maximum 1 600 caractères par base, selon la place disponible. Les faits doivent être justifiés par les extraits.

Pour créer une synthèse à partir d’un échantillon de passages indexés, choisissez **Régénérer** puis **Remplacer la note**. Cette action remplace immédiatement la note enregistrée dans `local-legal.md` ainsi que les modifications en cours. Relisez le résultat et enregistrez vos éventuelles corrections.

Avant de retirer une base, exportez les conversations à conserver. **Retirer de l’index** laisse les fichiers d’origine sur le serveur et supprime la copie locale des pages dans le cas d’un site. Les conversations liées sont conservées en base de données mais deviennent inaccessibles, y compris dans l’historique de l’administrateur.

## Ajouter un site internet comme base documentaire

Pour essayer cette fonction, créez une base **Site internet** nommée « Crèches à Paris ». Copiez l’adresse de la page [Demander une place en crèche](https://www.paris.fr/pages/petite-enfance-les-demarches-217) de la Ville de Paris dans le champ d’adresse.

Utilisez l’adresse HTTPS finale, sans identifiant ni paramètres. En partant d’une page précise, vous limitez le périmètre de la recherche. Dans **Pages**, filtrez par titre ou par adresse et vérifiez les pages indexées.

Vous pouvez interroger les premières pages pendant l’import. La mention **Copie partielle** indique que la première synchronisation complète n’a pas encore abouti. La fiche affiche ensuite la date de la dernière réussite. Si une mise à jour échoue, la copie précédente reste disponible. La synchronisation est prévue toutes les 24 heures. **Synchroniser** permet d’anticiper cette échéance quand aucune opération n’est en cours et que les imports sont autorisés.

Choisissez **Interroger**, laissez **Web** désactivé et posez par exemple « Comment inscrire mon enfant en crèche ? ». Ouvrez la source citée et contrôlez les coordonnées, les dates et les pièces demandées. Les résultats dépendent du contenu du site et de la dernière [synchronisation réussie](docs/installation.md#indexer-un-site-internet-ou-une-rubrique).

## Ajouter des sources publiques à une réponse

Cliquez sur **Web**, saisissez une requête publique distincte de votre question (300 caractères maximum sur une seule ligne) et vérifiez la destination indiquée. Validez avec **Ajouter à cette question**. L’autorisation ne vaut que pour le prochain envoi. Vous pouvez retirer la recherche avant d’envoyer votre question.

| Valeur du champ Web | Traitement |
| --- | --- |
| `site:www.paris.fr` ou une adresse HTTPS seule | Le serveur consulte directement le site ou la rubrique et classe localement les extraits de 30 pages HTML au maximum. |
| `inscription crèche site:www.paris.fr` | DuckDuckGo reçoit le contenu du champ Web, filtre compris. L’application exploite les extraits de recherche. |

[<img src="docs/screenshots/web.png" width="520" alt="Avec site:www.paris.fr, la fenêtre Recherche Web annonce une consultation directe en HTTPS avant le clic sur Ajouter à cette question.">](docs/screenshots/web.png)

N’inscrivez aucune donnée personnelle ou confidentielle dans le champ Web. La question principale, les documents et l’historique restent sur le serveur. En cas d’échec, l’application signale le problème et conserve les éventuels passages des bases locales. Elle ne bascule pas automatiquement vers une autre recherche publique.

Pour écarter les bases sélectionnées, cochez **Web uniquement**. Si un fil leur était lié, un nouveau fil s’ouvre sans ses pièces. Si vous avez joint un fichier avant le premier envoi, l’option s’appelle **Web et pièce jointe** et conserve ce fichier. Pour revenir au fonds interne après l’envoi, sélectionnez à nouveau la base souhaitée.

### Formulaires

Pour une copie locale ou une lecture directe, le serveur ajoute un bouton si la réponse finale cite la source et si **un seul lien admissible** ressort de l’ensemble des pages citées. **Formulaire de réservation** ouvre le formulaire sur la page. **Formulaire de pré-inscription** ouvre le PDF identifié sur le même site. Le serveur ne soumet aucune demande. En l’absence de bouton, ouvrez la page citée et vérifiez la démarche à suivre.

## Retrouver et partager une réponse

Dans **Historique**, utilisez la loupe pour filtrer les conversations par titre. Dans le menu **Options** du fil, modifiez le titre puis cliquez sur **Enregistrer**, ou choisissez **Supprimer** et confirmez la suppression définitive des messages et pièces.

| Action | Contenu obtenu |
| --- | --- |
| **Copier la réponse**, sous le texte | La réponse et les adresses des pages citées. Les avertissements et le verdict restent dans le fil. |
| **Exporter la conversation en Markdown**, bouton de téléchargement en haut du fil | Le fichier `conversation-public-ai.md` contient les questions, les réponses, les références des sources, les avertissements et les verdicts disponibles. Les fichiers d’origine et la liste détaillée des extraits restent hors de l’export. |

Relisez les données avant de les transmettre. Avec un compte e-mail ou une clé nominative, l’historique reste associé au compte et à ses autorisations. Avec une clé générale, il dépend d’un cookie du navigateur. Exportez les fils à conserver avant de cliquer sur **Se déconnecter**, qui efface ce cookie. La session expire au bout de 12 heures au maximum ou après un redémarrage du serveur.

## Recette sur Mac

La commande [recette-mac.command](recette-mac.command) teste l’installation avec de vraies générations locales sur des pièces fictives. Prévoyez Docker Desktop, Python et Ollama, le dossier documentaire par défaut `data/corpus`, les clés générales d’administration et de lecture et la vérification activée. Le dossier `recette-salles` doit pouvoir être associé à une base distincte. Si vous avez désactivé la lecture générale avec `ALLOW_SHARED_READER=false`, utilisez une instance de test où elle reste active.

- À la première installation, le lanceur crée le projet Docker `local-legal-recette` en accès local. Il réutilise `mistral-small3.2:latest` s’il le détecte sur le Mac. Sinon, il choisit le modèle automatiquement.
- Avec un fichier `.env` existant, le script vérifie l’instance puis tente de la démarrer si nécessaire. Pour tester une modification du code, lancez d’abord [actualiser-mac.command](actualiser-mac.command) et attendez la fin de la reconstruction.

Depuis le dossier du projet, exécutez `./recette-mac.command` ou ouvrez le fichier dans le Finder. Le test crée ou réutilise la base « Recette · Réservation des salles » et conserve les trois documents. Les quatre questions sont envoyées séparément, sans historique. Voici les contrôles attendus.

| Question envoyée | Éléments attendus | Source |
| --- | --- | --- |
| Pour 65 places assises, quelle salle convient et combien de jours à l’avance faut-il déposer la demande ? Citez le fichier. | Tilleuls, au moins 30 jours à l’avance | [reservation_salles.md](examples/reservation_salles.md) |
| Combien de micros sont disponibles dans la salle des Tilleuls ? Citez le fichier. | Trois micros | [equipement.csv](examples/recette-salles/equipement.csv) |
| Quelle référence donner au retrait des clés des Tilleuls ? Citez la page du PDF. | LILAS-742 | [cles.pdf](examples/recette-salles/cles.pdf), page 1 |
| Quand doit-on rendre les clés après la manifestation ? Citez la page du PDF. | Le premier jour ouvré suivant la manifestation, avant 10 heures | [cles.pdf](examples/recette-salles/cles.pdf), page 2 |

Le script vérifie l’indexation, la recherche hybride, les réponses, les citations et les verdicts. Il conserve un journal privé dans `test-results/`. Les questions du test ne figurent pas dans l’historique. Pour contrôler le scan à la main, connectez-vous comme **Lecteur**, interrogez la base de recette avec la dernière question, dépliez les extraits et ouvrez la page 2 du PDF.

## Résoudre un problème

Pour résoudre une indisponibilité, commencez par **État du serveur**. Vérifiez les lignes **Base de données**, **Moteur Ollama**, **Réponses** et **Indexation**. Le libellé **Disponible** confirme la présence du service ou du modèle. La recette vérifie qu’il répond effectivement à vos questions.

| Problème | Première vérification |
| --- | --- |
| Je ne vois pas **Mes documents**. | Connectez-vous par e-mail. Avec une clé, choisissez **Joindre** pour analyser un fichier dans une conversation. |
| Je ne vois pas **Importer** dans une base. | Seul un administrateur peut importer des documents dans une base partagée. Les bases de sites se mettent à jour par synchronisation. |
| **Web** ou **Site internet** est absent. | Dans **État du serveur**, contrôlez séparément **Recherche Web sur demande** et **Lecture et import de sites publics**. Une copie déjà indexée reste consultable si sa synchronisation est désactivée. |
| Un fichier reçu reste **Non indexé**. | Suivez les étapes pour [vérifier l’indexation](#vérifier-lindexation). |
| Un fichier est refusé. | Vérifiez son [format et sa taille](#formats-et-limites). Essayez un nom court, sans deux-points. Pour une base, vérifiez aussi si un fichier du même nom existe déjà. |
| Un passage manque dans la réponse. | Pour une base, ouvrez **Documents** et vérifiez l’indexation, puis essayez **Rechercher un extrait** avec une expression précise. Pour une pièce jointe, vérifiez si un avertissement signale une lecture partielle. |
| Les premiers mots apparaissent puis la réponse change. | Le contrôle peut entraîner une révision. Attendez la fin de la vérification avant de copier le texte. |
| Je ne retrouve plus une conversation. | Vérifiez le compte utilisé et vos droits actuels sur toutes les bases du fil. Avec une clé générale, la déconnexion fait perdre l’accès à l’historique du navigateur. |

[Administrer le serveur](docs/installation.md#4-exploiter-le-serveur) · [Comprendre les délais](docs/modeles.md#comprendre-le-temps-de-réponse) · [Configurer les modèles](docs/modeles.md) · [Lancer les tests](docs/developpement.md)
