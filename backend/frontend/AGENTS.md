# Interface et accessibilité

[Index des métiers](../../AGENTS.md) · [Guide utilisateur](../../README.fr.md) · [Tests de parcours](../../e2e/AGENTS.md)

## Choisir le bon fichier

| Intervention | Point d’entrée |
| --- | --- |
| Navigation, sélection des bases et espace de conversation | [index.html](index.html), [app.js](app.js), [styles.css](styles.css) |
| Connexion, renouvellement du mot de passe, profil et déconnexion | [login.js](login.js) |
| Bibliothèque partagée, suivi des imports, notes et synchronisation | [catalog.js](catalog.js) |
| Liste des fils, ouverture, renommage, suppression et export | [history.js](history.js) |
| Lecture du flux NDJSON et envoi de pièces par fichier ou identifiant | [stream.js](stream.js) |
| Comptes, groupes, accès par base et journal | [admin.js](admin.js), [admin.css](admin.css) |
| Bibliothèque personnelle et sélection d’un fichier | [personal.js](personal.js), [personal.css](personal.css) |
| Rendu des réponses, citations et tableaux | [render.js](render.js) |
| Transport HTTP du serveur installé | [api.js](api.js) et [contrat HTTP](../../docs/api.md) |

Conservez l’ordre des scripts différés dans le HTML. Pour une ressource nécessaire avant connexion, vérifiez la liste des chemins publics dans [http_middleware.py](../http_middleware.py) et les ressources communes du [générateur de démo](../../demo/build.py). Échappez les données insérées dans le HTML avec `esc` ou affectez-les à `textContent`.

## Suivre une interaction

1. En fin de fichier, `app.js` fournit aux contrôleurs le transport `request` et les fonctions de l’interface. Les écrans relisent la sélection et la session à la demande. Les réponses tardives du catalogue et de l’historique sont ignorées grâce à leur numéro de requête.
2. Après une connexion réussie, `boot` demande les bases et les conversations. En cas de renouvellement obligatoire, seul le formulaire de mot de passe doit apparaître.
3. À l’envoi, `stream.js` prépare la pièce et transmet le signal d’annulation. Le transport renvoie la réponse brute pour `/chat` et `/chat/attachment`. Le lecteur attend des lignes JSON complètes, y compris si un caractère accentué est réparti sur deux fragments. Une réponse interrompue sans événement `done` reste un brouillon.
4. Le [transport de démonstration](../../demo/transport.js) remplace `api.js` dans le site statique. Le même lecteur interprète les réponses préparées et les réponses du serveur local.

Les contrôles d’accès relèvent du serveur. Dans l’interface, vérifiez qu’un changement de compte ne laisse visibles ni titre de conversation, ni extrait, ni pièce jointe du compte précédent.

## Vérifier depuis la racine

```bash
for file in backend/frontend/*.js; do node --check "$file"; done
node --test e2e/*.test.cjs
```

Les [tests de flux](../../e2e/stream.test.cjs) injectent des réponses en mémoire. Les [tests du rendu](../../e2e/render.test.cjs) couvrent les références et les tableaux. Testez le parcours modifié au clavier et sur mobile. Pour une évolution commune à la [démo GitHub Pages](../../demo/), contrôlez aussi le rendu généré par `python demo/build.py` avec les seuls exemples fictifs.
