# Tests de parcours et recette

[Index des métiers](../AGENTS.md) · [Interface](../backend/frontend/AGENTS.md) · [Environnement de test](../docs/developpement.md#préparer-un-environnement-isolé)

## Choisir le scénario

Depuis la racine, lancez `node --test e2e/render.test.cjs` pour le [rendu des références](render.test.cjs). Ce test fonctionne sans serveur.

Pour les [parcours Chromium](test_ui.py), préparez PostgreSQL avec pgvector, des dossiers temporaires et des clés éphémères. Suivez la [procédure ordinateur et mobile](../docs/developpement.md#interface-sur-ordinateur-et-mobile). Quand le serveur de test répond sur `E2E_URL`, lancez la suite complète ou ciblez le parcours de l’annuaire.

```bash
python -m pytest -ra e2e/test_ui.py
python -m pytest -ra e2e/test_ui.py -k account_and_group
```

Gardez des contextes de navigateur distincts pour l’administrateur et l’agent. Vérifiez le changement du mot de passe temporaire, les droits hérités, les fichiers personnels et la fermeture de session après désactivation. Utilisez des données fictives et des noms uniques. Les attentes Playwright permettent de vérifier l’état affiché sans imposer de temporisation fixe.

## Distinguer les essais sur installation

[check_deployment.py](check_deployment.py) vérifie le certificat HTTPS ou l’inférence selon le scénario de la [CI](../.github/workflows/ci.yml). La [recette sur Mac](../README.fr.md#recette-sur-mac) utilise les modèles installés. Son [script](recette.py) copie trois exemples dans `data/corpus/recette-salles`, contrôle les réponses et leurs citations puis laisse la base disponible. Tenez compte de cette écriture lors du choix de l’instance.

La [démo GitHub Pages](../demo/) simule les services dans le navigateur. Les essais de cette démo ne valident ni la persistance ni les autorisations de l’API réelle.
