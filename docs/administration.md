# Administrer les comptes et les groupes

[Accueil](../README.md) · [Guide des agents](../README.fr.md) · [Installation](installation.md) · [API](api.md) · [Essayer sur des données fictives](https://ppgranger.github.io/local-legal/)

Ouvrez **Administration** en bas du panneau latéral. Sur mobile, ouvrez d’abord le menu. Les quatre vues servent à retrouver un compte, organiser des groupes, contrôler une base et relire le journal. Les captures utilisent les comptes fictifs de « Paris · Démonstration ».

[![L’annuaire affiche le nom, le courriel, le rôle, les groupes et l’état de chaque compte.](screenshots/utilisateurs.png)](screenshots/utilisateurs.png)

## Créer le premier compte administrateur

1. Sur le serveur, ouvrez [Public AI](http://127.0.0.1:8000) ou l’adresse HTTPS de votre installation. Cliquez sur **Clé d’accès**. Utilisez `LOCAL_LEGAL_ADMIN_TOKEN` du fichier privé `.env`.
2. Dans **Administration → Utilisateurs**, cliquez sur **Nouvel utilisateur**. Saisissez votre nom et votre adresse e-mail professionnelle, puis choisissez **Administrateur**. Laissez **Compte actif** coché.
3. Définissez un mot de passe de 15 à 256 caractères ou cliquez sur **Générer**. Conservez-le avant de valider. L’application enregistre une empreinte Argon2id et ne permet pas de retrouver le mot de passe.
4. Testez le compte dans une fenêtre privée, via **E-mail**. Si le changement est imposé, saisissez le mot de passe actuel et deux fois le nouveau, puis reconnectez-vous. Vérifiez que vous voyez **Administration**.
5. Conservez la clé générale d’administration dans le coffre de la DSI. Elle permet de reprendre la gestion en cas de perte du dernier accès nominatif.

Le courriel sert d’identifiant unique, sans distinction de casse. Le serveur ne vérifie pas la boîte de réception et n’envoie aucun e-mail. Pour un autre agent, laissez le changement de mot de passe obligatoire et transmettez le mot de passe provisoire par un canal sécurisé.

## Organiser les services

Dans **Groupes → Nouveau groupe**, renseignez un nom et, si utile, une description. Sélectionnez les membres et les bases. Vous pouvez d’abord préparer un groupe vide puis y affecter des comptes depuis leurs fiches.

| Exemple de service | Attribution | Résultat pour un lecteur |
| --- | --- | --- |
| Vie associative | Salles municipales | Accès aux règlements et aux pièces de cette base. |
| Services techniques | Équipements | Accès à l’inventaire. |
| Accueil du public | Toutes les bases actuelles et futures | Accès en lecture à toute nouvelle base, sans gestion des comptes. |
| Mission temporaire | Aucune base | Conversations sur pièces jointes et espace personnel. |

[![Trois groupes présentent leur effectif et le nombre de bases accessibles.](screenshots/groupes.png)](screenshots/groupes.png)

**Les droits s’additionnent.** Camille appartient à Vie associative et Services techniques. Elle consulte donc les deux bases. Un accès direct permet d’ajouter une exception à un compte. Pour retirer l’accès à une base, retirez toutes les attributions qui la couvrent. Supprimer un groupe conserve ses membres et les bases.

Le rôle **Administrateur** ouvre toutes les bases partagées et la gestion du service. Attribuez le rôle **Lecteur** avec toutes les bases à un agent qui doit seulement les consulter. Avant de créer une base sensible, vérifiez les bénéficiaires de l’accès à toutes les bases.

## Gérer un compte

Recherchez le nom, l’e-mail ou le groupe dans **Utilisateurs**. Filtrez par rôle ou état. Le crayon ouvre la fiche. La synthèse des accès suit les cases cochées. Enregistrez puis vérifiez le résultat dans **Accès par base**.

[![Camille hérite de deux bases par ses groupes. Sa fiche permet aussi de réinitialiser son mot de passe et de fermer les sessions.](screenshots/profil.png)](screenshots/profil.png)

| Besoin | Action et effet |
| --- | --- |
| Changement de service | Modifiez les groupes et les accès directs. Le serveur réévalue les droits à la requête suivante. Un fil lié à une base devenue inaccessible disparaît, titre compris. Il redevient visible si tous les droits nécessaires reviennent. |
| Changement de nom ou d’adresse | Modifiez le compte existant pour conserver ses fichiers et ses conversations. Modifier l’e-mail ou le rôle invalide les sessions. |
| Mot de passe oublié | Vérifiez l’identité de l’agent. Cliquez sur **Réinitialiser le mot de passe**, puis imposez le changement à la prochaine connexion. Les sessions en cours sont révoquées. |
| Poste laissé ouvert | Cliquez sur **Fermer les sessions**. L’agent pourra se reconnecter. Les contenus déjà affichés ou téléchargés ne sont pas effacés à distance. |
| Absence ou départ à confirmer | Décochez **Compte actif** puis enregistrez. Les sessions sont révoquées et les données conservées. Pour le retour, réactivez le compte et contrôlez ses groupes. |
| Suppression définitive | Choisissez **Supprimer le compte** et confirmez. Les conversations, les pièces des fils et les originaux personnels sont supprimés. Les bases partagées restent en place. Recréer la même adresse crée un nouveau compte vide. |

Vous ne pouvez pas supprimer, désactiver ou rétrograder votre propre compte administrateur. Pour changer votre mot de passe, cliquez sur votre nom dans le panneau latéral. Une réinitialisation permet au détenteur du mot de passe provisoire de se connecter comme l’agent. Réservez cette opération aux personnes habilitées.

## Contrôler les habilitations

Dans **Accès par base**, choisissez une base et recherchez l’agent. La ligne indique les groupes concernés, l’accès direct ou l’administration. Seuls les comptes e-mail actifs figurent dans cette vue. Vérifiez séparément les [clés nominatives et générales](installation.md#clés-nominatives).

[![La vue Accès par base explique pourquoi chacun des quatre comptes actifs a accès aux équipements.](screenshots/acces.png)](screenshots/acces.png)

Dans **Journal**, consultez les 100 opérations les plus récentes. Vous y retrouvez la date, l’auteur, l’action et la cible. Les opérations effectuées avec une clé d’administration partagent le même libellé d’auteur. Le journal conserve les traces administratives après suppression d’un compte. Il ne contient pas les conversations, les mots de passe ni le contenu des documents. Définissez la durée de conservation des journaux et des sauvegardes avec les responsables du service.

### Vérification avec deux profils

1. Créez deux comptes lecteurs de test, dont un seul appartient au groupe autorisé. Connectez-les dans des profils de navigateur distincts.
2. Sur le premier, interrogez la base. Dans **Mes documents**, ajoutez une pièce fictive. Vérifiez depuis l’autre compte que le fichier, le fil et la base sont absents.
3. Retirez le premier lecteur du groupe. Actualisez son écran et vérifiez que seule sa pièce personnelle reste disponible. Réattribuez le groupe puis vérifiez le retour du fil.
4. Désactivez les comptes d’essai, contrôlez le journal puis retirez les données fictives selon la procédure du service.
