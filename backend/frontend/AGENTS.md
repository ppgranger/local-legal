# Interface et accessibilité

[Index des métiers](../../AGENTS.md) · [Guide utilisateur](../../README.fr.md) · [Tests de parcours](../../e2e/AGENTS.md)

## Choisir le bon fichier

| Intervention | Point d’entrée |
| --- | --- |
| Navigation, connexion, conversation, bases partagées | [index.html](index.html), [app.js](app.js), [styles.css](styles.css) |
| Comptes, groupes, accès par base et journal | [admin.js](admin.js), [admin.css](admin.css) |
| Bibliothèque personnelle et sélection d’un fichier | [personal.js](personal.js), [personal.css](personal.css) |
| Rendu des réponses, citations et tableaux | [render.js](render.js) |
| Transport HTTP réel, extrait de `app.js` | [api.js](api.js) et [contrat HTTP](../../docs/api.md) |

Conservez l’ordre des scripts différés dans le HTML. Pour une ressource nécessaire avant connexion, vérifiez la liste des chemins publics dans [auth.py](../auth.py). Échappez les données insérées dans le HTML avec `esc` ou affectez-les à `textContent`.

Dans `request`, préservez la lecture en continu de `/chat` et `/chat/attachment`. Le code de conversation consomme les événements au fil de leur arrivée et peut interrompre la requête.

Les contrôles d’accès relèvent du serveur. Dans l’interface, vérifiez qu’un changement de compte ne laisse visibles ni titre de conversation, ni extrait, ni pièce jointe du compte précédent.

## Vérifier depuis la racine

```bash
for file in backend/frontend/*.js; do node --check "$file"; done
node --test e2e/render.test.cjs
```

Testez le parcours modifié au clavier et sur mobile. Pour une évolution commune à la [démo GitHub Pages](../../demo/), contrôlez aussi le rendu généré par `python demo/build.py` avec les seuls exemples fictifs.
