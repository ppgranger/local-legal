# Démonstration interactive de Public AI

[Ouvrir la démonstration](https://ppgranger.github.io/local-legal/) · [Projet](../README.md) · [Guide de maintenance](AGENTS.md)

La démo démarre sur la conversation de Camille. Dépliez l’extrait pour vérifier la capacité des salles, puis ouvrez **Scénarios**. Essayez **Alice · Administration** et ajoutez Lina au groupe « Services techniques ». Passez à **Lina · Agent** pour voir apparaître la base « Équipements ».

Les données et les réponses sont fictives. Les opérations sont simulées dans la mémoire de l’onglet. La démo propose des fichiers intégrés et ne demande ni connexion ni modèle. **Réinitialiser la démo** ou recharger la page efface les essais. Les liens de téléchargement fournissent des documents d’exemple. Utilisez uniquement des données fictives.

## Construire et vérifier

Depuis la racine du dépôt, utilisez Python 3.12 ou plus récent. La construction ne requiert que la bibliothèque standard.

```bash
python demo/build.py
python -m http.server 8081 --bind 127.0.0.1 --directory demo/dist
```

Ouvrez [la démo locale](http://127.0.0.1:8081/). Dans l’[environnement de développement](../docs/developpement.md#interface-sur-ordinateur-et-mobile) avec Chromium, lancez `python -m pytest -q demo/test_pages.py`. Ces tests fonctionnent sans PostgreSQL, sans clé et sans serveur.

## Publication

Le [workflow GitHub Pages](../.github/workflows/pages.yml) vérifie puis publie uniquement `demo/dist/` après modification de la démo ou des ressources partagées sur `main`. Dans un fork, sélectionnez **GitHub Actions** comme source de Pages et adaptez les liens publics. Le site et l’application installée partagent les mêmes composants d’interface. Le simulateur n’est jamais chargé par le serveur de production.
