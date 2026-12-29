# Tests de parcours et recette

[Index des métiers](../AGENTS.md) · [Interface](../backend/frontend/AGENTS.md) · [Environnement de test](../docs/developpement.md#préparer-un-environnement-isolé)

## Choisir le scénario

Depuis la racine, lancez `node --test e2e/*.test.cjs` pour le [rendu des références](render.test.cjs) et la [lecture des flux de réponse](stream.test.cjs). Ces tests fonctionnent sans serveur.

La recette HTTPS de [check_deployment.py](check_deployment.py) compare la page d’accueil et les ressources servies avant connexion aux fichiers du dépôt. Une sonde de santé réussie ne garantit pas que le compte du conteneur peut lire l’interface.

Pour les [parcours Chromium](test_ui.py), préparez PostgreSQL avec pgvector, des dossiers temporaires et des clés éphémères. Suivez la [procédure ordinateur et mobile](../docs/developpement.md#interface-sur-ordinateur-et-mobile). Quand le serveur de test répond sur `E2E_URL`, lancez la suite complète ou ciblez le parcours de l’annuaire.

```bash
python -m pytest -ra e2e/test_ui.py
python -m pytest -ra e2e/test_ui.py -k account_and_group
```

Gardez des contextes de navigateur distincts pour l’administrateur et l’agent. Vérifiez le changement du mot de passe temporaire, les droits hérités, les fichiers personnels et la fermeture de session après désactivation. Utilisez des données fictives et des noms uniques. Les attentes Playwright permettent de vérifier l’état affiché sans imposer de temporisation fixe.

## Vérifier les recettes sans serveur

Les recettes de génération partagent [acceptance_client.py](acceptance_client.py). Le client cible la boucle locale sur le port de l’installation. Par défaut, il interroge le serveur en lecture. Les opérations de gestion demandent explicitement la clé administrateur. Gardez les clés, les en-têtes et les fichiers de configuration hors des rapports.

`Answer.from_events` reconstitue la réponse à partir du flux NDJSON. Un événement `revised` remplace le texte déjà produit. Un événement `error` interrompt la lecture. Contrôlez aussi la fin du flux, l’origine des extraits et le verdict. Les [tests du client](../deploy/test_recette.py) fournissent les événements et les réponses HTTP sans contacter de serveur.

```bash
python -m unittest discover -s deploy -p test_recette.py
```

## Distinguer les essais sur installation

| Scénario | Conditions et effets |
| --- | --- |
| `python e2e/check_deployment.py tls` | Reproduisez la [configuration HTTPS de la CI](../.github/workflows/ci.yml) avec la passerelle sur `127.0.0.1:8443`. Le [script](check_deployment.py) vérifie le certificat, les cookies et les sondes avec le moteur arrêté. |
| `python e2e/check_deployment.py inference` | Sur une installation de test neuve, suivez le scénario d’inférence de la CI. Il attend la pièce fictive `accueil/consigne.txt`, crée une base et contrôle la recherche hybride ainsi que la réponse du modèle. |
| [Recette sur Mac](../README.fr.md#recette-sur-mac) | [recette.py](recette.py) dépose trois exemples dans `data/corpus/recette-salles`, contrôle les réponses et leurs citations puis laisse la base disponible. Un nouveau passage force la reconnaissance de texte. |

Les deux scénarios de génération utilisent les clés générales de l’instance de test. Si la clé de lecture a été désactivée sur le serveur de la collectivité, choisissez une instance de recette distincte. La [démo GitHub Pages](../demo/) simule les services dans le navigateur. Validez la persistance et les autorisations réelles sur le serveur de test.
