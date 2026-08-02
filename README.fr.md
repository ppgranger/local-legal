<a id="top"></a>

# local-legal

**Un assistant juridique qui lit vos dossiers et ne les envoie nulle part.**

English: [README.md](README.md)

---

local-legal est un assistant à récupération augmentée destiné aux avocats. Vous
lui désignez un dossier de pièces — PDF, Word, scans — et vous posez vos
questions en français courant. Il répond en rattachant chaque affirmation à sa
source, avec un lien qui ouvre le bon document à la bonne page, et un second
modèle audite chaque réponse avant qu'elle vous parvienne.

Tout tourne sur votre machine. Le modèle de langage, les embeddings, la base
vectorielle, l'historique des conversations : en local. Aucune clé d'API à
coller, aucun compte à créer, aucune télémétrie, et aucune requête ne quitte la
machine tant que vous ne cochez pas la recherche internet, qui est optionnelle.

Cette contrainte est le sujet même du projet. Les pièces d'un avocat sont
couvertes par le secret professionnel. Les confier à un service hébergé —
chiffré, conforme au RGPD, peu importe — revient à confier la garde de documents
couverts par le secret à un tiers. Alors c'est le modèle qui vient aux pièces.

> [!IMPORTANT]
> **Ceci est une preuve de concept technique, pas un produit juridique.**
>
> local-legal ne donne pas de conseil juridique et ne remplace pas un avocat. Les
> modèles de langage se trompent, y compris d'une manière qui paraît assurée et
> bien sourcée. Chaque réponse doit être lue, confrontée à la source citée, et
> validée par un professionnel qualifié avant d'être invoquée ou suivie d'effet.
> Rien ici ne crée de relation avocat-client, et l'auteur décline toute
> responsabilité quant à l'usage qui en est fait. Si vous avez un problème
> juridique, consultez un avocat.

---

## Sommaire

[Ce qu'il fait](#fonctionnalites) · [La recherche](#recherche) ·
[Matériel](#materiel) · [Installation](#installation) ·
[Légifrance](#legifrance) · [Configuration](#configuration) ·
[Développement](#developpement) · [Licence](#licence)

---

<a id="fonctionnalites"></a>

## Ce qu'il fait

**Des réponses fondées sur vos pièces.** Vous posez une question, vous cochez les
affaires à interroger, et la réponse revient avec chaque affirmation rattachée à
sa source. Chaque citation ouvre le PDF d'origine à la bonne page — l'objectif
étant que vous puissiez vérifier d'un clic, pas que vous croyiez le modèle sur
parole.

**Un second modèle audite le premier.** Une fois la réponse rédigée, une passe
distincte la relit face aux passages retenus et cherche les affirmations que les
sources ne soutiennent pas. S'il en trouve une, la réponse est révisée avant de
vous parvenir, et le verdict est affiché. C'est un contrôle adversarial, pas un
tampon.

**Les pièces sont indexées au fil de l'eau.** Vous rattachez une affaire à un
dossier, et son contenu est extrait, découpé selon la structure juridique,
vectorisé et indexé. Les PDF scannés passent par l'OCR. Un observateur reprend
les fichiers que vous ajoutez ou modifiez ensuite.

**Rien n'est cherché sans être coché.** Il n'existe pas de « chercher partout »
par défaut : dans un cabinet, ce serait faire remonter le dossier d'un autre
client.

**Le droit français, également en local.** Un service compagnon optionnel
([local-legal-ref](https://github.com/ppgranger/local-legal-ref)) sert le corpus
juridique public — codes et décisions issus des données ouvertes de la DILA — via
une API REST locale. Les articles reviennent avec leur date de vigueur, ce qui
permet de voir que l'article 1382 est devenu 1240. Voir [Légifrance](#legifrance).

**Recherche internet optionnelle.** Désactivée par défaut. Quand vous l'activez,
seule votre question sort — jamais le contenu des pièces — et l'interface le dit
explicitement.

---

<a id="recherche"></a>

## La recherche

La recherche est hybride : un canal vectoriel et un canal lexical, fusionnés par
Reciprocal Rank Fusion.

Le canal vectoriel retrouve les passages qui disent la même chose avec d'autres
mots. Le canal lexical (`tsvector`/GIN) retrouve ce à quoi un embedding est
aveugle : numéros de requête, identifiants ECLI, numéros d'article, noms
propres. Aucun des deux ne suffit seul, et leurs angles morts sont à peu près
complémentaires.

Le modèle d'embedding est `BAAI/bge-m3`, retenu après mesure face à
`multilingual-e5-base` et `-large` sur 30 questions et 1119 chunks réels. Le
classement est à égalité avec e5-large (écart P@10 de 0,017 en faveur de bge-m3,
Wilcoxon p = 0,389 — non significatif). Ce qui les sépare, c'est l'échelle des
scores : une question sans réponse dans le corpus sort à 0,45 avec bge-m3 contre
0,82 avec la famille E5, dont l'entraînement contrastif comprime l'échelle quelle
que soit la taille du modèle. Un score qui ne distingue pas le pertinent du
hors-sujet ne fonde aucun seuil, et le garde-fou doit pouvoir dire « je n'ai rien
trouvé ».

---

<a id="materiel"></a>

## Matériel

La contrainte qui commande, c'est la mémoire. Le modèle de génération par défaut
est un Mistral de 24 milliards de paramètres quantifié en Q4_K_M, soit 15 Go qui
doivent rester résidents pendant l'usage.

| | Minimum | Confortable |
|---|---|---|
| Machine | Mac Apple Silicon (M1 ou plus récent) | M1 Pro/Max ou plus récent |
| Mémoire unifiée | 16 Go, avec un modèle plus petit | **32 Go** |
| Disque libre | ~35 Go | 50 Go et plus |

**Pourquoi Apple Silicon.** Ollama tourne nativement sur l'hôte pour accéder au
GPU Metal ; Docker Desktop ne l'expose pas au conteneur. Sur un Mac Intel tout
fonctionne encore, mais la génération retombe sur le CPU et devient assez lente
pour être pénible. Linux avec un GPU NVIDIA n'est pas pris en charge tel quel,
même si rien dans la conception ne l'interdit.

**Pourquoi 32 Go.** macOS plafonne la mémoire allouable au GPU à environ 75 % de
la mémoire physique — soit ~24 Go sur une machine de 32. Les 15 Go du modèle et
son cache KV y tiennent avec de la marge. Sur 16 Go le plafond tombe à ~12 Go et
le modèle par défaut ne rentre pas : réglez `CHAT_MODEL` sur plus petit
(`ministral-3:8b`, `mistral:7b`) en acceptant un raisonnement plus faible.

**Détail du disque**, mesuré :

```
mistral-small3.2  Q4_K_M      15 Go    génération + vérification
bge-m3                       1,2 Go    embeddings
image du backend             532 Mo    sans torch — Ollama sert tous les modèles
pgvector/pgvector:pg16       640 Mo
données PostgreSQL                     croît avec votre corpus
```

Le service Légifrance est à part, et bien plus gros : sa base pèse **22 Go** sur
cette machine, avec sept codes et un fonds de jurisprudence indexés. Vous pouvez
vous en passer si seules vos pièces vous intéressent.

---

<a id="installation"></a>

## Installation

**Prérequis :** [Docker Desktop](https://www.docker.com/products/docker-desktop/)
et [Ollama](https://ollama.com). Ollama doit être natif, pas conteneurisé.

```bash
brew install ollama
brew services start ollama

ollama pull mistral-small3.2      # génération et vérification
ollama pull bge-m3                # embeddings

git clone https://github.com/ppgranger/local-legal.git
cd local-legal
docker compose up -d --build      # backend + PostgreSQL/pgvector

open http://localhost:8000
```

Il existe aussi `install.command`, un script à double-cliquer qui fait la même
chose en vérifiant ses prérequis au passage.

L'OCR (Tesseract avec les données françaises, et Poppler) est embarqué dans
l'image du backend — rien à installer côté hôte.

**Premier démarrage.** La base est vide. local-legal n'embarque aucun corpus
d'exemple ni aucune affaire de démonstration : la première affaire est celle que
vous créez, en désignant un dossier de votre machine.

---

<a id="legifrance"></a>

## Grounding Légifrance

[local-legal-ref](https://github.com/ppgranger/local-legal-ref) est un projet
séparé qui ingère les jeux de données ouverts de la DILA et les expose via une
API REST locale. local-legal lui parle en HTTP et ne touche jamais ni sa base ni
ses modèles. Le corpus est du droit public, donc rien de confidentiel n'est en
jeu — mais il reste local malgré tout.

Deux décisions de conception méritent d'être connues.

**Seules les sources entièrement indexées sont proposées.** L'indexation
vectorielle se fait code par code et prend du temps : le sélecteur ne liste un
code qu'une fois son index terminé. Ce qui n'est pas correctement cherchable
n'est pas sélectionnable — c'est ce qui permet à la recherche d'être
inconditionnellement hybride, sans mode à régler. Un code absent de la liste
n'est pas cassé : il n'est pas encore prêt.

**Chaque recherche est bornée au droit en vigueur du jour.** Sans cette borne, le
corpus DILA rend aussi du droit voté mais pas encore applicable. Mesuré sur
« notification du droit de se taire en garde à vue » : les trois premiers
résultats venaient de la recodification de novembre 2025 du Code de procédure
pénale, applicable au 1er janvier 2029. Pertinents, et faux. Avec la borne,
l'article 63-1 — le texte qui s'applique — arrive en tête. Une abrogation à effet
différé est délibérément conservée : ce texte s'applique encore aujourd'hui. Vous
pouvez aussi demander une date précise, pour voir le droit tel qu'il était à la
date des faits.

---

<a id="configuration"></a>

## Configuration

Tout est lu dans [`backend/config.py`](backend/config.py) et surchargeable via
`.env` (voir [`.env.example`](.env.example)) ou `docker-compose.yml`.

| Variable | Défaut | Rôle |
|---|---|---|
| `CHAT_MODEL` | `mistral-small3.2` | Génération et vérification |
| `EMBED_MODEL` | `bge-m3` | Embeddings. En changer purge et reconstruit l'index vectoriel |
| `EMBED_DIM` | `1024` | Doit correspondre au modèle |
| `LOCAL_LEGAL_ROOT` | _(vide)_ | Restreint les dossiers indexables |
| `VERIFY_ENABLED` | `true` | `false` échange l'audit contre de la vitesse |
| `LEGALREF_URL` | `http://host.docker.internal:8001` | Le service Légifrance |
| `LEGALREF_LIMIT` | `5` | Extraits ajoutés au contexte, par source |
| `CORS_ORIGINS` | _(vide)_ | À laisser vide : le frontend est servi par le backend |

---

<a id="developpement"></a>

## Développement

```bash
cd backend
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

pytest                                  # 100 tests
ruff check . && ruff format --check .
```

Le code du backend est monté dans le conteneur et uvicorn tourne avec
`--reload` : éditer un `.py` redémarre le processus tout seul, éditer le frontend
ne demande qu'un rafraîchissement du navigateur. Un rebuild n'est nécessaire que
pour `requirements.txt` ou le Dockerfile.

Les tests d'intégration base sont ignorés si PostgreSQL n'est pas joignable. Ceux
qui exercent des chemins destructeurs (`DROP` de la table `chunks`) tournent dans
une transaction toujours annulée : `pytest` ne peut pas abîmer votre index.

---

<a id="licence"></a>

## Licence

[PolyForm Noncommercial 1.0.0](LICENSE). Vous pouvez utiliser, modifier et
partager librement à des fins **non commerciales** — usage personnel, étude,
recherche, associations, institutions publiques. L'usage commercial n'est pas
concédé ; si vous le souhaitez, ouvrez une issue.

À noter : c'est du **source ouvert à la lecture, pas de l'open source** au sens
de l'OSI — une licence qui restreint le domaine d'usage ne répond pas à cette
définition. Le code est là pour être lu, audité et exécuté, ce qui est la
propriété qui compte pour un outil manipulant des pièces couvertes par le secret.
