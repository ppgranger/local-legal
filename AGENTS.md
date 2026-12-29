# Public AI · Guide des métiers et thésaurus

Public AI aide un agent à retrouver une information et à en contrôler la source. Commencez par le [parcours utilisateur](README.fr.md) ou la [démo sans modèle](demo/README.md). Pour modifier le projet, choisissez le métier concerné, lisez sa fiche et suivez le parcours des données ci-dessous. Les chemins de commande partent de la racine du dépôt.

## Trouver le bon guide

| Métier ou tâche | Guide de travail | Point d’entrée |
| --- | --- | --- |
| Agent d’accueil, chargé de dossier, vie associative | [Exemples et recette](examples/AGENTS.md) | [Poser une question](README.fr.md#interroger-une-base) |
| Documentaliste, responsable de fonds | [Documents et recherche](backend/AGENTS.md#fonds-documentaires) | [Importer et indexer](README.fr.md#créer-et-alimenter-une-base) |
| Gestionnaire des comptes et des habilitations | [Identité et confidentialité](backend/AGENTS.md#comptes-et-droits) | [Administrer les accès](docs/administration.md) |
| Développement API et traitement des documents | [Serveur et persistance](backend/AGENTS.md) | [Contrat HTTP](docs/api.md) |
| Recherche, modèles et évaluation | [Réponse et sources](backend/AGENTS.md#réponses-et-sources) | [Modèles](docs/modeles.md) |
| Conception d’interface et accessibilité | [Interface](backend/frontend/AGENTS.md) | [Structure des écrans](backend/frontend/index.html) |
| Qualité et intégration | [Tests serveur](backend/tests/AGENTS.md) et [parcours navigateur](e2e/AGENTS.md) | [Environnement isolé](docs/developpement.md#préparer-un-environnement-isolé) |
| DSI, exploitation et sauvegardes | [Déploiement](deploy/AGENTS.md) | [Installer et maintenir](docs/installation.md) |
| Rédaction et accompagnement | [Documentation](docs/AGENTS.md) | [Accueil du projet](README.md) |
| Présentation et publication | [Démo statique](demo/AGENTS.md) et [intégration continue](.github/AGENTS.md) | [Workflow Pages](.github/workflows/pages.yml) |

## Comment le service fonctionne

1. **Connexion.** Le navigateur charge les ressources locales. L’API valide une clé ou un compte e-mail, crée un cookie de session et recalcule les droits du compte à chaque requête. Le serveur décide de l’accès, même si une action est masquée dans l’interface.
2. **Attribution.** Une base partagée devient visible par accès direct, par appartenance à un groupe ou par rôle administrateur. Retirer un groupe n’annule pas les autres droits. Vérifiez le résultat dans **Accès par base** et avec un compte lecteur distinct.
3. **Documents.** Les originaux partagés sont sous la racine documentaire. PostgreSQL conserve les passages, les vecteurs et les copies de sites. Les documents personnels suivent un circuit séparé. **Interroger** copie leur texte dans un fil privé lors de l’envoi.
4. **Réponse.** Le serveur vérifie le propriétaire du fil et sa sélection de bases. Il classe les extraits, construit la demande à Ollama et transmet les événements au navigateur. Le contrôle automatique peut corriger la réponse. Le lecteur vérifie ensuite l’original.
5. **Retrait.** Perdre l’accès à une seule base du fil masque ce fil, y compris son titre. La désactivation conserve les données du compte. Sa suppression efface ses conversations, pièces et documents personnels. Les sauvegardes et le journal ont leur propre cycle de conservation.

## Thésaurus

| Terme recherché | Autres termes et identifiants du code | Renvoi |
| --- | --- | --- |
| Base documentaire | fonds, dossier, corpus, `affaire`, `grounding` | [Fonds](backend/AGENTS.md#fonds-documentaires) |
| Compte | agent, lecteur, administrateur, identité, `user_id`, clé | [Comptes](backend/AGENTS.md#comptes-et-droits) |
| Habilitation | permission, rôle, groupe, membre, `all_bases` | [Administration](docs/administration.md) |
| Conversation | fil, historique, propriétaire, `owner`, `conversation_id` | [Confidentialité](backend/AGENTS.md#conversations-et-pièces) |
| Pièce jointe | document personnel, original, copie, `attachment_id`, `personal_document_id` | [Trois usages](README.fr.md#mes-documents) |
| Extrait | passage, source, citation, `chunk`, recherche hybride, RAG | [Réponse](backend/AGENTS.md#réponses-et-sources) |
| Synchronisation | veille, scan, OCR, indexation, site, copie locale | [Fonds](backend/AGENTS.md#fonds-documentaires) |
| Conception | responsabilités, SOLID, Python, Google, typage, Ruff, mypy | [Règles et exemples](docs/developpement.md#conception-et-style-python) |
| Recette | validation, parcours, test de bout en bout, E2E | [Qualité](e2e/AGENTS.md) |
| Démonstration | visite, exemple, Paris, Pages | [Démo](demo/AGENTS.md) |
| Installation | Compose, migration, `local-legal`, sauvegarde, restauration | [Exploitation](deploy/AGENTS.md) |

## Avant de livrer

- Gardez les textes utilisateur et les guides en français. Préservez les noms techniques des API et les anciennes installations lors d’une évolution.
- Utilisez une base et un corpus de test distincts. N’exposez jamais de clés, de fichiers de service, d’exports privés ou de captures de comptes réels dans le dépôt ou la démo.
- Rejouez les tests adaptés à la modification. Pour les droits, vérifiez un cas autorisé, un refus et un retrait en cours de session. Pour l’interface, contrôlez le clavier et le mobile.
- En cas de changement de parcours, actualisez la fiche métier, le contrat et le guide illustré concernés. Ajoutez ici un renvoi si un nouveau `AGENTS.md` apparaît.
