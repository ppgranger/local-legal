<a id="top"></a>

# local-legal : l'assistant juridique IA qui tourne sur votre machine

**IA à récupération augmentée pour cabinets d'avocats. Elle lit les pièces de vos dossiers, répond en citant ses sources à la page près, et rien ne quitte votre ordinateur.**

English: [README.md](README.md) · Projet compagnon : [local-legal-ref](https://github.com/ppgranger/local-legal-ref)

![Tourne entièrement sur votre machine, sans aucun service cloud](https://img.shields.io/badge/100%25-local-2ea44f?style=for-the-badge)
![Aucun cloud : les pièces ne sont jamais envoyées à un tiers](https://img.shields.io/badge/cloud-aucun-1f2a44?style=for-the-badge)
![Secret professionnel préservé par construction](https://img.shields.io/badge/secret%20professionnel-préservé-6b46c1?style=for-the-badge)

![Licence réservée aux avocats et élèves avocats français](https://img.shields.io/badge/licence-avocats%20français-critical)
![100 tests automatisés au vert](https://img.shields.io/badge/tests-100%20passing-brightgreen)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab)
![Backend FastAPI asynchrone](https://img.shields.io/badge/FastAPI-async-009688)
![PostgreSQL 16 avec l'extension vectorielle pgvector](https://img.shields.io/badge/PostgreSQL-16%20+%20pgvector-336791)
![Ollama accéléré par le GPU Metal d'Apple](https://img.shields.io/badge/Ollama-GPU%20Metal-black)

---

![L'interface de local-legal : une question juridique traitée à partir des pièces indexées, avec des sources cliquables et un vérificateur indépendant qui a signalé la réponse comme non étayée](docs/screenshots/conversation.png)

*Une réponse fondée sur l'affaire cochée, sourcée pièce par pièce, et auditée par
un second modèle. Ici le vérificateur l'a rejetée : les extraits ne soutiennent
effectivement pas la conclusion, et il le dit au lieu de prendre un ton assuré.*

---

local-legal est un assistant à récupération augmentée destiné aux avocats. Vous
lui désignez un dossier de pièces (PDF, Word, scans) et vous posez vos questions
en français courant. Il répond en rattachant chaque affirmation à sa source, avec
un lien qui ouvre le bon document à la bonne page, et un second modèle audite
chaque réponse avant qu'elle vous parvienne.

Tout tourne sur votre machine. Le modèle de langage, les embeddings, la base
vectorielle, l'historique des conversations : en local. Aucune clé d'API à
coller, aucun compte à créer, aucune télémétrie, et aucune requête ne quitte la
machine tant que vous ne cochez pas la recherche internet, qui est optionnelle.

Cette contrainte est le sujet même du projet. Les pièces d'un avocat sont
couvertes par le secret professionnel. Les confier à un service hébergé, chiffré
ou conforme au RGPD, revient à confier la garde de documents couverts par le
secret à un tiers. Alors c'est le modèle qui vient aux pièces.

> [!CAUTION]
> ## À lire avant toute chose
>
> **Ceci est une preuve de concept technique. Ce n'est pas un produit juridique,
> et cela ne constitue pas un conseil juridique.**
>
> **S'en servir ne dispense jamais du conseil d'un professionnel du droit.** Ce
> qu'il produit est une synthèse écrite par un modèle de langage. Elle peut être
> fausse, incomplète, périmée, ou fondée sur une source mal lue, et elle le dira
> exactement du même ton assuré et proprement sourcé que lorsqu'elle a raison.
> Rien dans la lecture de la réponse ne permet de distinguer les deux de façon
> fiable. Chaque réponse doit être confrontée aux sources qu'elle cite, et le
> jugement reste celui du professionnel.
>
> **Aucune responsabilité n'est acceptée en cas d'erreur.** Ni pour une réponse
> fausse, ni pour une exception omise, un article abrogé, une citation inventée,
> ni pour quoi que ce soit qui serait fait ou non fait sur cette base. Rien ici
> ne crée de relation avocat-client avec l'auteur et n'engage sa responsabilité
> professionnelle.
>
> **Si vous avez un problème juridique, consultez un avocat.**
>
> **Qui a le droit de s'en servir.** La licence est réservée aux avocats et
> élèves avocats français, pour leurs études et leurs propres dossiers. La
> revente, l'exploitation commerciale, la redistribution et la réutilisation sont
> interdites. Voir [Licence](#licence).

---

## Sommaire

[Ce qu'il fait](#fonctionnalites) · [Le pipeline](#pipeline) ·
[La recherche](#recherche) · [Le modèle d'embedding](#embeddings) ·
[La vérification](#verification) · [Architecture](#architecture) ·
[Matériel](#materiel) · [Installation](#installation) ·
[Légifrance](#legifrance) · [Configuration](#configuration) ·
[Développement](#developpement) · [FAQ](#faq) ·
[Feuille de route](#roadmap) · [Licence](#licence)

---

<a id="fonctionnalites"></a>

## Ce qu'il fait

**Des réponses fondées sur vos pièces.** Vous posez une question, vous cochez les
affaires à interroger, et la réponse revient avec chaque affirmation rattachée à
sa source. Chaque citation ouvre le PDF d'origine à la bonne page, pour que vous
puissiez vérifier d'un clic plutôt que croire le modèle sur parole.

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

**Le droit français, également en local.** Un service compagnon optionnel,
[local-legal-ref](https://github.com/ppgranger/local-legal-ref), sert le corpus
juridique public (codes et décisions issus des données ouvertes de la DILA) via
une API REST locale. Les articles reviennent avec leur date de vigueur, ce qui
permet de voir que l'article 1382 est devenu 1240. Voir
[Légifrance](#legifrance).

**Recherche internet optionnelle.** Désactivée par défaut. Quand vous l'activez,
seule votre question sort, jamais le contenu des pièces, et l'interface le dit
explicitement.

![Le choix de la source juridique à interroger : le sélecteur ne liste que les codes et bases de jurisprudence dont l'index vectoriel est terminé](docs/screenshots/sources.png)

*Les sources se choisissent explicitement. Le sélecteur Légifrance ne liste que
ce qui est entièrement indexé, si bien qu'un index à moitié construit ne peut pas
être interrogé par mégarde.*

---

<a id="pipeline"></a>

## Le pipeline

Chaque étape est locale, et chaque étage dégrade proprement si le suivant est
indisponible.

```mermaid
flowchart LR
    Q["Question"] --> E["Embedding<br/>bge-m3 · GPU Metal"]
    E --> S["Recherche hybride<br/>pgvector HNSW + tsvector/GIN"]
    S --> C["Contexte<br/>pièces + note d'affaire<br/>+ Légifrance / web si activés"]
    C --> G["Rédaction<br/>mistral-small3.2<br/>raisonnement + réponse sourcée"]
    G --> V["Vérification<br/>passe adversariale distincte"]
    V -->|APPROVED| R["Réponse affichée<br/>+ verdict + sources cliquables"]
    V -->|REVISE| W["Réécriture,<br/>puis nouvel audit"]
    W --> V
    V -->|REJECT| R
```

L'indexation se fait en amont, déclenchée par l'observateur de dossiers :

1. **Extraction.** PDF (texte natif, ou OCR Tesseract pour les scans), `.docx`,
   `.txt`, `.md`. Les offsets de page sont conservés pour que les citations
   ouvrent la bonne page.
2. **Découpage juridique.** Le texte est coupé aux frontières naturelles
   (`Article`, `Considérant`, `Attendu que`, `Sur le … moyen`,
   `PAR CES MOTIFS`). Un article court reste entier ; seuls les blocs trop longs
   passent en fenêtre glissante.
3. **Embedding.** Chaque chunk passe par `bge-m3` (1024 dimensions) via Ollama,
   sur le GPU, en parallélisme borné.
4. **Stockage.** PostgreSQL/pgvector, avec un index HNSW cosinus.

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

---

<a id="embeddings"></a>

## Le modèle d'embedding

Le canal vectoriel vaut ce que vaut son encodeur. Le choix a donc été mesuré,
pas hérité d'un classement générique : mêmes 1119 chunks, mêmes 30 questions
d'avocat réparties sur cinq arrêts, même code de classement, seul l'encodeur
change.

| Modèle | Params | Dim | P@5 | P@10 | MRR | Écart pertinent / hors-sujet | Score max sur une question **sans réponse** |
|---|---:|---:|---:|---:|---:|---:|---:|
| `multilingual-e5-base` | 278 M | 768 | 0,807 | 0,770 | 0,940 | 0,075 | 0,831 |
| `multilingual-e5-large` | 560 M | 1024 | **0,867** | **0,807** | **0,950** | 0,076 | 0,819 |
| **`BAAI/bge-m3`** | 567 M | 1024 | 0,853 | 0,790 | 0,946 | **0,262** | **0,445** |

Sur la qualité du classement, `bge-m3` et `e5-large` sont à égalité. Test de
Wilcoxon apparié sur les 30 questions : e5-large devant de 0,017 en P@10,
`p = 0,389`, ce qui n'est pas significatif, avec le même résultat 22 fois sur 30.
Comparer `bge-m3` à `e5-base` n'aurait pas eu de sens : moitié moins gros, et
l'écart e5-large / e5-base est, lui, bien réel (`p = 0,022`).

Ce qui départage, c'est l'échelle des scores. Sur une question dont le corpus ne
contient aucune réponse, comme la révision triennale d'un loyer commercial ou le
barème des droits de succession, E5 répond quand même 0,82, le niveau d'un bon
résultat. `bge-m3` s'effondre à 0,45. La marge entre « le dossier contient la
réponse » et « le dossier ne contient rien » est de 0,041 pour E5 contre 0,188
pour `bge-m3`, soit 4,6 fois plus large.

Ce n'est pas une question de taille : `e5-large` a exactement le même écart tassé
que `e5-base` (0,076 contre 0,075). C'est un trait de la famille E5, dont
l'entraînement contrastif comprime l'échelle quel que soit le nombre de
paramètres. Un score qui ne distingue pas le pertinent du hors-sujet ne fonde
aucun seuil, et dans un outil dont le garde-fou doit pouvoir dire « je n'ai rien
trouvé », c'est disqualifiant.

Deux conséquences pratiques :

- **La quantification d'Ollama ne coûte rien.** Le `bge-m3` servi par Ollama
  (GGUF F16) et `BAAI/bge-m3` en fp32 produisent les mêmes vecteurs : cosinus
  médian de 1,0000 (minimum 0,9998) chunk par chunk, et le même passage en tête
  30 fois sur 30. Changer de runtime ne demanderait aucune réindexation.
- **Aucun préfixe à gérer.** E5 exige `query: ` et `passage: ` de façon
  asymétrique ; les inverser ne lève aucune erreur et dégrade le rappel en
  silence. `bge-m3` n'en attend aucun.

**Ce que ce banc ne prouve pas.** La vérité terrain est au niveau du document,
pas du passage : un chunk du bon arrêt n'est pas nécessairement pertinent, donc
les P@k sont optimistes, également pour les trois. Le corpus était de la
jurisprudence CEDH, ni des codes ni des actes. Et il mesure le vectoriel seul :
en production la fusion hybride change la donne, et c'est elle qui rattrape les
références exactes qu'aucun des trois ne retrouve.

---

<a id="verification"></a>

## La vérification

Beaucoup d'assistants « citent leurs sources ». Rien là-dedans ne garantit que la
source dit ce que la réponse prétend, et c'est le risque qui compte en droit :
une jurisprudence inventée, un article mal numéroté, une conclusion que la pièce
ne soutient pas.

Il y a trois lignes de défense.

```mermaid
flowchart TB
    A["Brouillon de réponse"] --> B{"Des pièces<br/>ont-elles été trouvées ?"}
    B -->|non| WARN1["Alerte : réponse non fondée sur le dossier"]
    B -->|oui| C{"La réponse<br/>cite-t-elle une source ?"}
    C -->|non| WARN2["Alerte : affirmation possiblement non étayée"]
    C -->|oui| D["Agent vérificateur<br/>« chaque affirmation est fausse<br/>tant qu'un extrait ne la prouve pas »"]
    D --> E{"Verdict"}
    E -->|APPROVED| OK["Réponse affichée"]
    E -->|REVISE| FIX["Le réviseur réécrit,<br/>puis nouvel audit"]
    FIX --> D
    E -->|REJECT| SHOW["Réponse affichée<br/>+ défauts listés"]
```

1. **Garde-fou de grounding.** Si la recherche ne remonte rien, ou si le modèle
   répond sans citer de source, un avertissement s'affiche immédiatement.
2. **Vérificateur indépendant.** Un second appel modèle, avec un system prompt
   adversarial (« chaque affirmation est fausse tant qu'un extrait ne la prouve
   pas »), reçoit exactement le même contexte que le rédacteur et rend un verdict
   JSON structuré (`APPROVED`, `REVISE` ou `REJECT`) avec la liste des défauts et
   leur gravité.
3. **Boucle de révision.** Une réponse `REVISE` est réécrite par un réviseur
   strictement contraint aux pièces, puis auditée à nouveau, dans la limite de
   `VERIFY_MAX_REVISIONS` cycles.

Le vérificateur est fail-safe : sur une erreur de parsing ou une exception, il ne
renvoie jamais `APPROVED` par défaut, il signale que la vérification n'a pas pu
aboutir.

Chaque réponse coûte un à trois appels modèle supplémentaires. `VERIFY_ENABLED`
permet de les échanger contre de la vitesse.

---

<a id="architecture"></a>

## Architecture

```mermaid
flowchart LR
    subgraph HOST["macOS, natif (GPU Metal)"]
        OLL["Ollama<br/>génération + embeddings"]
        FILES["Dossiers d'affaires<br/>($HOME monté)"]
    end
    subgraph DOCKER["Docker Compose"]
        BE["Backend FastAPI<br/>RAG · observateur · OCR<br/>+ frontend statique"]
        DB[("PostgreSQL + pgvector<br/>index HNSW")]
    end
    UI["Interface web<br/>chat + admin"] <--> BE
    BE <-->|host.docker.internal| OLL
    BE <--> DB
    BE -->|lit / surveille| FILES
```

Un seul runtime de modèles, et il est natif. Ollama est le seul composant qui a
besoin du GPU Metal, et il sert à la fois la génération et les embeddings, donc
un seul endroit où gérer, mettre à jour et surveiller les modèles.

| Composant | Où | Rôle |
|---|---|---|
| **Ollama** | natif | LLM (`mistral-small3.2`) et embeddings (`bge-m3`) sur GPU, 10 à 20 fois la vitesse CPU. Atteint via `host.docker.internal`. |
| **Backend FastAPI** | Docker | Sert le frontend, indexe (OCR compris), surveille les dossiers. Image de ~530 Mo, sans torch. |
| **PostgreSQL + pgvector** | Docker | Une seule base ACID pour tout l'état : vecteurs (HNSW), affaires, index-state, conversations. |

Quelques choix assumés :

- **La surveillance des dossiers** se fait par scrutation dans le conteneur
  (`WATCH_MODE=polling`, ~15 s) plutôt que par événements. Cela vient de ce que
  les événements de l'hôte ne remontaient pas au conteneur. Remesuré depuis, ils
  remontent bien sur les versions actuelles de Docker Desktop, si bien que la
  scrutation est devenue un défaut prudent plutôt qu'une nécessité.
- **Pas d'étape de build côté frontend.** Une page statique servie par le backend
  (`index.html`, `styles.css`, `render.js`, `app.js`). `marked` et `DOMPurify`
  sont vendorés localement : aucun appel réseau, l'interface marche hors ligne.
- **Cohérence du modèle d'embedding.** Le couple (modèle, dimension) est mémorisé
  en base. S'il change au démarrage, l'index est purgé et reconstruit
  automatiquement, parce que deux modèles ne partagent pas le même espace
  vectoriel et que les mélanger corromprait la recherche en silence.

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
la mémoire physique, soit ~24 Go sur une machine de 32. Les 15 Go du modèle et
son cache KV y tiennent avec de la marge. Sur 16 Go le plafond tombe à ~12 Go et
le modèle par défaut ne rentre pas : réglez `CHAT_MODEL` sur plus petit
(`ministral-3:8b`, `mistral:7b`) en acceptant un raisonnement plus faible.

**Détail du disque**, mesuré :

```
mistral-small3.2  Q4_K_M      15 Go    génération + vérification
bge-m3                       1,2 Go    embeddings
image du backend             532 Mo    sans torch, Ollama sert tous les modèles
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
l'image du backend, il n'y a donc rien à installer côté hôte.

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
jeu, mais il reste local malgré tout.

Deux décisions de conception méritent d'être connues.

**Seules les sources entièrement indexées sont proposées.** L'indexation
vectorielle se fait code par code et prend du temps : le sélecteur ne liste un
code qu'une fois son index terminé. Ce qui n'est pas correctement cherchable
n'est pas sélectionnable, ce qui permet à la recherche d'être inconditionnellement
hybride, sans mode à régler. Un code absent de la liste n'est pas cassé : il
n'est pas encore prêt.

**Chaque recherche est bornée au droit en vigueur du jour.** Sans cette borne, le
corpus DILA rend aussi du droit voté mais pas encore applicable. Mesuré sur
« notification du droit de se taire en garde à vue » : les trois premiers
résultats venaient de la recodification de novembre 2025 du Code de procédure
pénale, applicable au 1er janvier 2029. Pertinents, et faux. Avec la borne,
l'article 63-1, le texte qui s'applique, arrive en tête. Une abrogation à effet
différé est délibérément conservée, puisque ce texte s'applique encore
aujourd'hui. Vous pouvez aussi demander une date précise, pour voir le droit tel
qu'il était à la date des faits.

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

<a id="faq"></a>

## FAQ

<details>
<summary><b>Mes dossiers quittent-ils vraiment jamais la machine ?</b></summary>

<br/>

Oui. Le modèle, les embeddings, la base vectorielle et l'historique sont locaux.
La seule exception est la recherche internet, strictement optionnelle : quand
vous la cochez, seule votre question part vers DuckDuckGo, jamais le contenu des
pièces, et l'interface le dit.
</details>

<details>
<summary><b>Ça fonctionne sans connexion ?</b></summary>

<br/>

Une fois installé, modèles Ollama téléchargés et images Docker construites, oui,
totalement. Il n'y a aucun appel réseau en fonctionnement normal.
</details>

<details>
<summary><b>L'assistant peut-il inventer une jurisprudence ?</b></summary>

<br/>

Le risque n'est jamais nul avec un modèle de langage. local-legal l'attaque sur
trois fronts : le system prompt interdit de répondre à partir d'autre chose que
les extraits fournis, un garde-fou signale toute réponse non sourcée, et un
vérificateur indépendant audite chaque réponse contre les pièces avant affichage
([détails](#verification)). Le verdict est affiché, et l'ensemble reste une aide
qu'un professionnel doit valider.
</details>

<details>
<summary><b>Est-ce un conseil juridique ?</b></summary>

<br/>

Non. C'est un outil d'analyse documentaire. Il produit une synthèse sourcée qu'un
avocat doit vérifier et valider avant tout usage.
</details>

<details>
<summary><b>Quel matériel faut-il ?</b></summary>

<br/>

Un Mac Apple Silicon avec 32 Go de mémoire unifiée pour le modèle 24B par défaut.
Sur plus modeste, pointez `CHAT_MODEL` sur `ministral-3:8b` ou `mistral:7b`. Voir
[Matériel](#materiel).
</details>

<details>
<summary><b>Puis-je changer de modèle ?</b></summary>

<br/>

Oui. `CHAT_MODEL` pour la génération, `EMBED_MODEL` pour les embeddings,
n'importe lequel servi par Ollama. Changer le modèle d'embedding reconstruit
l'index automatiquement, proprement.
</details>

<details>
<summary><b>Combien ça coûte ?</b></summary>

<br/>

Rien à faire tourner : modèles à poids ouverts, aucune API payante, votre
matériel est le seul coût. La licence, elle, est non commerciale, donc voir
[Licence](#licence).
</details>

<details>
<summary><b>Et sur Windows ou Linux ?</b></summary>

<br/>

Le projet est pensé pour macOS, où le GPU Metal impose qu'Ollama tourne
nativement. Sur un serveur Linux l'architecture Docker se transpose directement
(Ollama sur GPU NVIDIA, surveillance par inotify), mais ce chemin n'est pas testé
ici.
</details>

---

<a id="roadmap"></a>

## Feuille de route

C'est un prototype solide, pas un produit multi-postes. À peu près par ordre de
proximité :

- **Authentification.** Brancher un fournisseur d'identité standard (OIDC/SSO)
  avant toute exposition réseau.
- **Traçabilité.** Journaliser quelle version du corpus et quelles sources ont
  produit chaque réponse, horodatées. Nécessaire à la documentation du rôle de
  l'IA qu'exige l'IA Act pour les usages à risque (échéance août 2026).
- **Validation humaine explicite.** Un état « validé par un avocat » sur chaque
  échange avant export ou archivage au dossier client.
- **OCR renforcé.** Pré-traitement d'image (déskew, binarisation) pour les scans
  de mauvaise qualité.
- **Reranking, optionnel.** Un cross-encoder classerait plus finement les
  résultats des questions longues. Écarté pour l'instant : cela réintroduirait
  torch (~4 Go) et un second runtime, et
  [`bge-m3` sépare déjà nettement](#embeddings). À reconsidérer si des passages
  mal classés apparaissent à l'usage.
- **Multi-utilisateurs.** PostgreSQL gère déjà la concurrence ; restent
  l'isolation des données par utilisateur et la mise à l'échelle de l'inférence.
  Ollama sérialise les générations, donc plusieurs instances ou GPU, et un
  `OLLAMA_HOST` dédié à l'indexation.

**Sauvegarde.** Tout l'état persistant tient dans une seule base : un `pg_dump`
du volume `pg_data` suffit. Les PDF et Word sources restent la vérité, et une
base perdue se reconstruit par réindexation.

---

<a id="licence"></a>

## Licence

**[Licence propre au projet, réservée aux avocats et élèves avocats
français](LICENSE).** Ce n'est pas de l'open source, ni du « source-available »
au sens habituel : elle restreint à la fois qui peut utiliser le logiciel et ce
qui peut en être fait.

**Qui.** Les personnes inscrites à un barreau français (avocats, y compris
honoraires, et avocats exerçant en France sous le titre d'un autre État membre de
l'UE), les élèves avocats inscrits en CRFPA ou en École des avocats, et les
structures d'exercice pour les dossiers traités par ces avocats. Personne
d'autre, pas même à des fins d'évaluation ou de test.

**Quoi.** L'exécuter, le copier pour son propre usage et le modifier, pour ses
propres dossiers (exercice rémunéré compris) et pour ses études, sa formation ou
sa recherche.

**Ce qui est interdit.** La revente, la location, la sous-licence, toute cession.
L'exploitation commerciale du logiciel lui-même : le proposer comme produit,
comme service en ligne, comme prestation d'hébergement ou d'intégration, ou
l'inclure dans une offre facturée à un tiers. La redistribution ou la
publication, y compris sur un dépôt public. La réutilisation de tout ou partie du
code dans un autre projet. L'usage comme données d'entraînement ou d'évaluation
d'un modèle d'apprentissage automatique.

La frontière entre « usage commercial interdit » et « vous pouvez vous en servir
dans votre exercice rémunéré » est tracée à dessein : ce qui est interdit, c'est
de vendre le logiciel ou son accès, pas d'exercer sa profession avec.

Le texte français du fichier [LICENSE](LICENSE) fait foi ; une traduction
anglaise le suit pour information. C'est une licence sur mesure : faites-la
relire avant de vous fier à sa portée exacte.

---

<sub>**Sujets :** assistant juridique IA · IA pour avocats · LLM local · IA
souveraine · intelligence artificielle cabinet d'avocats · RAG juridique ·
recherche documentaire juridique · droit français · Légifrance · jurisprudence ·
code civil · code pénal · legaltech · secret professionnel · confidentialité ·
RGPD · auto-hébergé · analyse de documents · OCR · Ollama · Mistral · pgvector ·
PostgreSQL · FastAPI · macOS · Apple Silicon</sub>

<a href="#top">Revenir en haut</a>
