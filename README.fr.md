<a id="top"></a>

# local-legal : recherche juridique et analyse de dossiers par IA, entièrement sur votre machine

**IA open source à récupération augmentée pour cabinets d'avocats. Elle lit les pièces d'un dossier, répond en citant ses sources à la page près, et ne transmet rien à l'extérieur.**

English: [README.md](README.md) · Projet compagnon : [local-legal-ref](https://github.com/ppgranger/local-legal-ref)

![Tourne entièrement sur votre machine, sans aucun service cloud](https://img.shields.io/badge/100%25-local-2ea44f?style=for-the-badge)
![Aucun cloud : les pièces ne sont jamais transmises à un tiers](https://img.shields.io/badge/cloud-aucun-1f2a44?style=for-the-badge)
![Secret professionnel préservé par construction](https://img.shields.io/badge/secret%20professionnel-préservé-6b46c1?style=for-the-badge)

![Distribué sous licence GNU Affero General Public License version 3](https://img.shields.io/badge/licence-AGPL--3.0-blue)
![100 tests automatisés au vert](https://img.shields.io/badge/tests-100%20passing-brightgreen)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab)
![Backend FastAPI asynchrone](https://img.shields.io/badge/FastAPI-async-009688)
![PostgreSQL 16 avec l'extension vectorielle pgvector](https://img.shields.io/badge/PostgreSQL-16%20+%20pgvector-336791)
![Ollama accéléré par le GPU Metal d'Apple](https://img.shields.io/badge/Ollama-GPU%20Metal-black)

---

![L'interface de local-legal : une question juridique traitée à partir des pièces indexées, avec des sources cliquables et un vérificateur indépendant qui a signalé la réponse comme non étayée](docs/screenshots/conversation.png)

*Une réponse fondée sur le dossier sélectionné, sourcée pièce par pièce, et
auditée par un second modèle. Ici le vérificateur a refusé de la valider : les
extraits retenus n'étayent pas la conclusion, et l'interface le signale plutôt
que de présenter la réponse comme acquise.*

---

## Présentation

local-legal est un assistant à récupération augmentée destiné aux professionnels
du droit. Un dossier est rattaché à un répertoire de pièces (PDF, Word, scans) ;
les questions se posent en langage naturel ; les réponses reviennent avec chaque
affirmation rattachée à sa source, et chaque citation ouvre la pièce d'origine à
la page utile.

Tous les composants sont locaux : le modèle de langage, les embeddings, la base
vectorielle et l'historique des conversations. Aucune clé d'API, aucun compte,
aucune télémétrie, et aucune requête sortante tant que la recherche internet
n'est pas explicitement activée.

Cette contrainte est la prémisse du projet, non sa limite. Les pièces d'un
dossier sont couvertes par le secret professionnel, et les confier à un service
hébergé, si bien sécurisé soit-il, transfère à un tiers la garde de documents
couverts par ce secret. local-legal inverse le dispositif : le modèle vient aux
pièces, les pièces ne bougent pas.

> [!CAUTION]
> ### À lire avant utilisation
>
> **local-legal est une preuve de concept technique. Ce n'est pas un produit
> juridique et cela ne constitue pas un conseil juridique.**
>
> **Cet outil ne remplace pas le jugement d'un professionnel du droit
> qualifié.** Ce qu'il produit est une synthèse générée par un modèle de langage,
> susceptible d'être inexacte, incomplète, périmée ou fondée sur une source mal
> interprétée. Une réponse fausse se présente sous la même forme mesurée et
> correctement sourcée qu'une réponse juste, et rien dans la lecture de la sortie
> ne permet de les distinguer de façon fiable. Chaque réponse doit être vérifiée
> contre les sources qu'elle cite.
>
> **Aucune responsabilité n'est acceptée en cas d'erreur**, qu'il s'agisse d'une
> affirmation inexacte, d'une exception omise, d'une disposition abrogée, d'une
> citation erronée, ou de tout acte ou abstention fondé sur l'une d'elles. Rien
> ici ne crée de relation avocat-client avec l'auteur ni n'engage sa
> responsabilité professionnelle.
>
> **Pour toute question juridique, consultez un avocat.**

---

## Sommaire

[Fonctionnalités](#fonctionnalites) · [Indexation et recherche](#pipeline) ·
[Recherche hybride](#recherche) · [Le modèle d'embedding](#embeddings) ·
[La vérification](#verification) · [Architecture](#architecture) ·
[Configuration matérielle](#materiel) · [Installation](#installation) ·
[Corpus juridique français](#legifrance) · [Configuration](#configuration) ·
[Développement](#developpement) · [FAQ](#faq) ·
[Feuille de route](#roadmap) · [Licence](#licence)

---

<a id="fonctionnalites"></a>

## Fonctionnalités

**Des réponses fondées sur les pièces du dossier.** Les questions ne reçoivent de
réponse qu'à partir des éléments retenus pour les dossiers sélectionnés, chaque
affirmation étant rattachée à sa source. Les citations ouvrent le PDF d'origine à
la page utile : la vérification tient en un clic, elle ne relève pas de la
confiance.

**Vérification indépendante de chaque réponse.** Une fois rédigée, la réponse est
relue par un modèle distinct face aux mêmes passages retenus, qui identifie les
affirmations que les sources n'étayent pas. Les réponses signalées sont révisées
avant d'être remises, et le verdict est affiché avec le résultat.

**Indexation continue.** Rattacher un dossier à un répertoire en extrait, découpe,
vectorise et indexe le contenu. Les PDF scannés passent par l'OCR. Un observateur
de fichiers reprend les pièces ajoutées ou modifiées ensuite.

**Périmètre explicite par dossier.** Rien n'est interrogé sans avoir été
sélectionné. Il n'existe pas de mode implicite « chercher partout », qui dans un
cabinet reviendrait à faire remonter le dossier d'un autre client.

**Le droit français, également hébergé localement.** Un service compagnon
optionnel, [local-legal-ref](https://github.com/ppgranger/local-legal-ref), sert
le corpus juridique public (codes et décisions issus des données ouvertes de la
DILA) via une API REST locale. Les dispositions reviennent avec leur date de
vigueur, ce qui distingue l'article 1382 de son successeur, l'article 1240. Voir
[Corpus juridique français](#legifrance).

**Recherche internet optionnelle.** Désactivée par défaut. Lorsqu'elle est
activée, seule la question est transmise, jamais le contenu des pièces, et
l'interface le signale explicitement.

![Le choix de la source juridique à interroger : le sélecteur ne liste que les codes et bases de jurisprudence dont l'index vectoriel est terminé](docs/screenshots/sources.png)

*Les sources se sélectionnent délibérément. Le sélecteur Légifrance ne liste que
les éléments entièrement indexés, de sorte qu'un index partiellement construit ne
peut pas être interrogé par inadvertance.*

---

<a id="pipeline"></a>

## Indexation et recherche

Chaque étape est locale, et chacune dégrade de façon prévisible si la suivante
est indisponible.

```mermaid
flowchart LR
    Q["Question"] --> E["Embedding<br/>bge-m3 · GPU Metal"]
    E --> S["Recherche hybride<br/>pgvector HNSW + tsvector/GIN"]
    S --> C["Contexte<br/>pièces + note de dossier<br/>+ Légifrance / web si activés"]
    C --> G["Rédaction<br/>mistral-small3.2<br/>raisonnement + réponse sourcée"]
    G --> V["Vérification<br/>passe adversariale indépendante"]
    V -->|APPROVED| R["Réponse affichée<br/>+ verdict + sources cliquables"]
    V -->|REVISE| W["Réécriture,<br/>puis nouvel audit"]
    W --> V
    V -->|REJECT| R
```

L'indexation intervient en amont, déclenchée par l'observateur de dossiers :

1. **Extraction.** PDF (texte natif, ou OCR Tesseract pour les scans), `.docx`,
   `.txt`, `.md`. Les offsets de page sont conservés afin que les citations
   pointent la bonne page.
2. **Découpage structuré.** Le texte est divisé aux frontières naturelles
   (`Article`, `Considérant`, `Attendu que`, `Sur le … moyen`,
   `PAR CES MOTIFS`). Un article court reste intact ; seuls les blocs trop longs
   passent en fenêtre glissante.
3. **Vectorisation.** Chaque chunk est encodé par `bge-m3` (1024 dimensions) via
   Ollama, sur le GPU, en parallélisme borné.
4. **Stockage.** PostgreSQL avec pgvector, derrière un index HNSW cosinus.

---

<a id="recherche"></a>

## Recherche hybride

La recherche associe un canal vectoriel et un canal lexical, fusionnés par
Reciprocal Rank Fusion.

Le canal vectoriel retrouve les passages qui expriment la même idée avec d'autres
mots. Le canal lexical (`tsvector`/GIN) retrouve ce qu'un embedding ne peut pas
voir : numéros de requête, identifiants ECLI, numéros d'article, noms propres.
Aucun des deux ne suffit seul, et leurs angles morts sont à peu près
complémentaires.

Une correspondance intégrale, c'est-à-dire un passage contenant tous les termes
de la requête, passe devant la fusion. Cela corrige une faiblesse connue du RRF,
qui dilue un passage remonté par un seul canal. C'est exactement la situation
d'un identifiant exact, que le canal vectoriel ne peut pas voir par construction.

### La question d'un praticien n'est pas une requête de moteur de recherche

Le canal lexical du référentiel exigeait à l'origine que tous les termes de la
question soient présents simultanément. La requête *« quelle est la durée maximum
de la garde à vue en cas de terrorisme »* se réduisait à

```
'quel' & 'dur' & 'maximum' & 'gard' & 'vu' & 'cas' & 'terror'
```

et ne correspondait à aucune disposition du Code de procédure pénale. Les mots
*quelle* et *cas* ne sont pas des mots vides en français : ils étaient donc exigés
comme les autres. En conséquence, le canal lexical, qui est celui qui place la
disposition applicable en tête, restait muet sur toute question formulée en
langage ordinaire, ne laissant que le canal vectoriel, lequel répondait dans le
bon domaine mais sur le mauvais point de droit.

| Extraits reçus par le modèle | |
|---|---|
| **Avant** | 706-25-24 · 706-25-23 · D32-21 · 706-25-26 · D142-1, tous relatifs aux mesures de sûreté postérieures à la condamnation, aucun sur la question posée |
| **Après** | 706-25-23 · R40-27 · **63** · 706-25-24 · **706-88**, les durées de droit commun et le régime applicable en matière de terrorisme |

Les termes sont désormais combinés par OU, mais uniquement en repli lorsque la
requête conjonctive ne rend rien. Appliqué systématiquement, le OU remplit le
canal lexical de correspondances faibles qui pèsent, dans la fusion, autant qu'un
résultat correct du canal vectoriel. Mesuré sur 15 questions dont la disposition
applicable est connue, à la limite opérationnelle de cinq extraits, la cible
apparaît dans **10 cas sur 15** avec le ET seul, **11 sur 15** avec le OU
systématique, et **12 sur 15** avec le OU en repli. Appliqué systématiquement, le
OU fait par ailleurs perdre l'article 63-1 sur le droit de se taire, que la
requête conjonctive plaçait en tête.

Aucune réécriture de la question n'est nécessaire. L'obstacle n'a jamais été la
façon de la formuler.

---

<a id="embeddings"></a>

## Le modèle d'embedding

Le canal vectoriel vaut ce que vaut son encodeur. Le choix a donc été mesuré,
plutôt qu'hérité d'un classement générique : corpus identique de 1119 chunks,
jeu identique de 30 questions de praticien réparties sur cinq arrêts, code de
classement identique ; seul l'encodeur varie.

| Modèle | Params | Dim | P@5 | P@10 | MRR | Écart pertinent / hors-sujet | Score max sur une question **sans réponse** |
|---|---:|---:|---:|---:|---:|---:|---:|
| `multilingual-e5-base` | 278 M | 768 | 0,807 | 0,770 | 0,940 | 0,075 | 0,831 |
| `multilingual-e5-large` | 560 M | 1024 | **0,867** | **0,807** | **0,950** | 0,076 | 0,819 |
| **`BAAI/bge-m3`** | 567 M | 1024 | 0,853 | 0,790 | 0,946 | **0,262** | **0,445** |

Sur la qualité du classement, `bge-m3` et `e5-large` sont équivalents. Un test de
Wilcoxon apparié sur les 30 questions place e5-large en tête de 0,017 en P@10 à
`p = 0,389`, ce qui n'est pas significatif, et les deux concordent sur 22
questions sur 30. Une comparaison avec `e5-base` n'aurait pas été instructive :
il est deux fois plus petit, et l'écart e5-large / e5-base est, lui, réel
(`p = 0,022`).

La différence décisive tient à l'échelle des scores. Confrontée à une question à
laquelle le corpus ne peut pas répondre, comme la révision triennale d'un loyer
commercial ou le barème des droits de succession, la famille E5 rend malgré tout
0,82, la valeur d'une bonne correspondance. `bge-m3` rend 0,45. La marge entre
« le dossier contient la réponse » et « le dossier ne contient rien » est de
0,041 pour E5 contre 0,188 pour `bge-m3`, soit environ 4,6 fois plus large.

Ce n'est pas une affaire de taille : `e5-large` présente la même échelle comprimée
que `e5-base` (0,076 contre 0,075). C'est une caractéristique de la famille E5,
dont l'entraînement contrastif comprime l'échelle indépendamment du nombre de
paramètres. Un score qui ne sépare pas le pertinent du hors-sujet ne peut fonder
aucun seuil, et dans un système dont le garde-fou doit pouvoir signaler qu'il n'a
rien trouvé, c'est rédhibitoire.

Deux conséquences pratiques en découlent :

- **La quantification d'Ollama est sans coût.** Le `bge-m3` servi par Ollama
  (GGUF F16) et `BAAI/bge-m3` en fp32 produisent des vecteurs identiques :
  cosinus médian de 1,0000 (minimum 0,9998) chunk par chunk, et le même passage
  en tête dans 30 cas sur 30. Changer de runtime n'exigerait aucune
  réindexation.
- **Aucun préfixe à gérer.** E5 attend `query: ` et `passage: ` de façon
  asymétrique ; les intervertir ne lève aucune erreur et dégrade le rappel en
  silence. `bge-m3` n'en attend aucun.

**Limites de ce banc.** La vérité terrain est établie au niveau du document et non
du passage : un chunk du bon arrêt n'est donc pas nécessairement pertinent, et les
P@k sont optimistes, également pour les trois modèles. Le corpus était constitué
de jurisprudence CEDH, non de codes ni d'actes réglementaires. Enfin, il mesure le
canal vectoriel isolément : en production la fusion hybride modifie le résultat,
et c'est elle qui rattrape les références exactes qu'aucun des trois modèles ne
retrouve.

---

<a id="verification"></a>

## La vérification

Citer ses sources ne garantit pas en soi qu'une source étaye l'affirmation qu'on
lui attribue, et c'est le risque qui compte en matière juridique : une
jurisprudence fabriquée, une disposition mal numérotée, une conclusion que la
pièce ne soutient pas.

Trois lignes de défense y répondent.

```mermaid
flowchart TB
    A["Brouillon de réponse"] --> B{"Des pièces<br/>ont-elles été trouvées ?"}
    B -->|non| WARN1["Alerte : réponse non fondée sur le dossier"]
    B -->|oui| C{"La réponse<br/>cite-t-elle une source ?"}
    C -->|non| WARN2["Alerte : affirmation possiblement non étayée"]
    C -->|oui| D["Vérificateur<br/>« chaque affirmation est fausse<br/>tant qu'un extrait ne l'établit pas »"]
    D --> E{"Verdict"}
    E -->|APPROVED| OK["Réponse affichée"]
    E -->|REVISE| FIX["Le réviseur réécrit,<br/>puis nouvel audit"]
    FIX --> D
    E -->|REJECT| SHOW["Réponse affichée<br/>+ défauts listés"]
```

1. **Garde-fou de grounding.** Si la recherche ne rend rien, ou si le modèle
   répond sans citer de source, une alerte est levée immédiatement.
2. **Vérificateur indépendant.** Un second appel modèle, doté d'un system prompt
   adversarial (« chaque affirmation est fausse tant qu'un extrait ne l'établit
   pas »), reçoit exactement le même contexte que le rédacteur et rend un verdict
   JSON structuré (`APPROVED`, `REVISE` ou `REJECT`) énumérant les défauts et
   leur gravité.
3. **Boucle de révision.** Une réponse marquée `REVISE` est réécrite par un
   réviseur strictement contraint aux pièces retenues, puis auditée à nouveau,
   dans la limite de `VERIFY_MAX_REVISIONS` cycles.

Le vérificateur est fail-safe : sur une erreur d'analyse ou une exception, il ne
rend jamais `APPROVED` par défaut, mais signale que la vérification n'a pas pu
aboutir.

Chaque réponse coûte un à trois appels modèle supplémentaires. `VERIFY_ENABLED`
désactive la passe lorsque le débit est préféré.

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
    UI["Interface web<br/>chat + administration"] <--> BE
    BE <-->|host.docker.internal| OLL
    BE <--> DB
    BE -->|lit / surveille| FILES
```

Un seul runtime de modèles, et il est natif. Ollama est le seul composant qui
requiert le GPU Metal, et il sert à la fois la génération et les embeddings : les
modèles se gèrent, se mettent à jour et se surveillent donc en un seul endroit.

| Composant | Emplacement | Rôle |
|---|---|---|
| **Ollama** | natif | LLM (`mistral-small3.2`) et embeddings (`bge-m3`) sur GPU, 10 à 20 fois le débit CPU. Atteint via `host.docker.internal`. |
| **Backend FastAPI** | Docker | Sert le frontend, réalise l'indexation y compris l'OCR, surveille les répertoires. Image de 532 Mo, sans dépendance à torch. |
| **PostgreSQL + pgvector** | Docker | Une base ACID unique pour tout l'état : vecteurs (HNSW), dossiers, index-state, conversations. |

Trois décisions d'ingénierie assumées :

- **La surveillance des répertoires procède par scrutation** dans le conteneur
  (`WATCH_MODE=polling`, environ 15 secondes) plutôt que par événements. Cela
  tient à ce que les événements de l'hôte ne remontaient pas au conteneur.
  Remesuré, ils remontent bien sur les versions actuelles de Docker Desktop : la
  scrutation est donc devenue un défaut prudent plutôt qu'une nécessité.
- **Aucune étape de build côté frontend.** Une page statique servie par le
  backend (`index.html`, `styles.css`, `render.js`, `app.js`). `marked` et
  `DOMPurify` sont vendorés localement, de sorte que l'interface n'émet aucune
  requête réseau et fonctionne hors ligne.
- **La cohérence du modèle d'embedding est vérifiée.** Le couple (modèle,
  dimension) est mémorisé en base. S'il change au démarrage, l'index est purgé et
  reconstruit automatiquement, deux modèles ne partageant pas le même espace
  vectoriel : les mélanger corromprait la recherche sans aucun symptôme visible.

---

<a id="materiel"></a>

## Configuration matérielle

La contrainte déterminante est la mémoire. Le modèle de génération par défaut est
un Mistral de 24 milliards de paramètres quantifié en Q4_K_M, occupant 15 Go qui
doivent rester résidents pendant l'usage.

| | Minimum | Recommandé |
|---|---|---|
| Machine | Mac Apple Silicon (M1 ou postérieur) | M1 Pro/Max ou postérieur |
| Mémoire unifiée | 16 Go, avec un modèle plus petit | **32 Go** |
| Disque libre | environ 35 Go | 50 Go ou plus |

**Pourquoi Apple Silicon.** Ollama tourne nativement sur l'hôte afin d'atteindre
le GPU Metal, que Docker Desktop n'expose pas au conteneur. Sur un Mac Intel le
système reste fonctionnel, mais la génération retombe sur le CPU et devient
sensiblement plus lente. Linux avec un GPU NVIDIA n'est pas pris en charge en
l'état, même si rien dans la conception ne l'interdit.

**Pourquoi 32 Go.** macOS plafonne la mémoire allouable au GPU à environ 75 % de
la mémoire physique, soit près de 24 Go sur une machine de 32. Les 15 Go du modèle
et son cache KV y tiennent avec de la marge. À 16 Go, le plafond tombe à environ
12 Go et le modèle par défaut n'y entre pas : `CHAT_MODEL` doit alors pointer un
modèle plus petit (`ministral-3:8b`, `mistral:7b`), au prix d'un raisonnement de
moindre qualité.

**Besoins en disque**, tels que mesurés :

```
mistral-small3.2  Q4_K_M      15 Go    génération + vérification
bge-m3                       1,2 Go    embeddings
image du backend             532 Mo    sans torch ; Ollama sert tous les modèles
pgvector/pgvector:pg16       640 Mo
données PostgreSQL                     croît avec le corpus
```

Le service Légifrance est distinct et sensiblement plus volumineux : sa base
occupe **22 Go** sur la machine de référence, avec sept codes et un fonds de
jurisprudence indexés. Il peut être omis lorsque seules les pièces du cabinet
sont nécessaires.

---

<a id="installation"></a>

## Installation

**Prérequis :** [Docker Desktop](https://www.docker.com/products/docker-desktop/)
et [Ollama](https://ollama.com). Ollama doit tourner nativement, pas en
conteneur.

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

`install.command` exécute la même séquence depuis un double-clic, en vérifiant
les prérequis au passage.

L'OCR (Tesseract avec les données linguistiques françaises, et Poppler) est
embarqué dans l'image du backend ; rien n'est requis côté hôte.

**Premier démarrage.** La base est vide. Aucun corpus d'exemple ni dossier de
démonstration n'est livré : le premier dossier est celui que vous créez en
rattachant un répertoire.

---

<a id="legifrance"></a>

## Corpus juridique français

[local-legal-ref](https://github.com/ppgranger/local-legal-ref) est un projet
distinct qui ingère les publications en données ouvertes de la DILA et les expose
via une API REST locale. local-legal communique avec lui en HTTP et n'accède
jamais ni à sa base ni à ses modèles. Le corpus relève du droit public : aucun
élément confidentiel n'est en jeu, mais il demeure local malgré tout.

Deux décisions de conception méritent explication.

**Seules les sources entièrement indexées sont proposées.** L'indexation
vectorielle procède code par code et demande un temps considérable : le sélecteur
ne liste un code qu'une fois son index terminé. Ce qui ne peut pas être
correctement interrogé ne peut pas être sélectionné, ce qui autorise une recherche
inconditionnellement hybride, sans mode à régler. Un code absent de la liste n'est
pas défectueux : il n'est pas encore prêt. Sept codes sont aujourd'hui complets,
dont le Code civil, le Code pénal, le Code de procédure pénale et le Code du
travail.

**Chaque recherche est bornée au droit en vigueur.** Sans cette borne, le corpus
DILA rend également du droit adopté mais pas encore applicable. Mesuré sur la
notification du droit de se taire en garde à vue, les trois premiers résultats
provenaient de la recodification de novembre 2025 du Code de procédure pénale,
applicable au 1er janvier 2029 : pertinents sur le fond, mais ce n'est pas le
droit applicable. Avec la borne, l'article 63-1 revient en tête. Une abrogation à
effet différé est délibérément conservée, une telle disposition demeurant en
vigueur aujourd'hui. Une date précise peut également être fournie, afin
d'établir l'état du droit à la date des faits.

---

<a id="configuration"></a>

## Configuration

Toute la configuration est lue dans [`backend/config.py`](backend/config.py) et
surchargeable via `.env` (voir [`.env.example`](.env.example)) ou
`docker-compose.yml`.

| Variable | Défaut | Rôle |
|---|---|---|
| `CHAT_MODEL` | `mistral-small3.2` | Génération et vérification |
| `EMBED_MODEL` | `bge-m3` | Embeddings. En changer purge et reconstruit l'index vectoriel |
| `EMBED_DIM` | `1024` | Doit correspondre au modèle |
| `LOCAL_LEGAL_ROOT` | _(vide)_ | Restreint les répertoires indexables |
| `VERIFY_ENABLED` | `true` | `false` échange la passe d'audit contre du débit |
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

Le code du backend est monté dans le conteneur et uvicorn tourne avec `--reload` :
éditer un `.py` redémarre le processus automatiquement, et éditer le frontend ne
demande qu'un rafraîchissement du navigateur. Une reconstruction n'est nécessaire
que pour `requirements.txt` ou le Dockerfile.

Les tests d'intégration base sont ignorés lorsque PostgreSQL n'est pas joignable.
Ceux qui exercent des chemins destructeurs, comme la suppression de la table
`chunks`, s'exécutent dans une transaction toujours annulée : `pytest` ne peut pas
endommager un index existant.

---

<a id="faq"></a>

## FAQ

<details>
<summary><b>Les pièces quittent-elles réellement jamais la machine ?</b></summary>

<br/>

Oui. Le modèle, les embeddings, la base vectorielle et l'historique sont tous
locaux. La seule exception est la recherche internet, strictement optionnelle :
lorsqu'elle est activée, seule la question est transmise à DuckDuckGo, jamais le
contenu des pièces, et l'interface le signale.
</details>

<details>
<summary><b>Le système fonctionne-t-il hors ligne ?</b></summary>

<br/>

Une fois installé, modèles Ollama téléchargés et images Docker construites,
entièrement. Aucune requête réseau n'est émise en fonctionnement normal.
</details>

<details>
<summary><b>L'outil peut-il fabriquer une jurisprudence ?</b></summary>

<br/>

Le risque n'est jamais nul avec un modèle de langage. local-legal y répond sur
trois fronts : le system prompt n'autorise à répondre qu'à partir des extraits
fournis, un garde-fou signale toute réponse non sourcée, et un vérificateur
indépendant audite chaque réponse contre les pièces avant affichage
([détails](#verification)). Le verdict est affiché, et la production demeure
soumise à validation professionnelle.
</details>

<details>
<summary><b>Est-ce un conseil juridique ?</b></summary>

<br/>

Non. C'est un outil d'analyse documentaire. Il produit une synthèse sourcée qu'un
avocat doit vérifier et valider avant tout usage.
</details>

<details>
<summary><b>Quelle configuration matérielle faut-il ?</b></summary>

<br/>

Un Mac Apple Silicon doté de 32 Go de mémoire unifiée pour le modèle 24B par
défaut. Sur une machine plus modeste, `CHAT_MODEL` peut pointer `ministral-3:8b`
ou `mistral:7b`. Voir [Configuration matérielle](#materiel).
</details>

<details>
<summary><b>Les modèles sont-ils interchangeables ?</b></summary>

<br/>

Oui. `CHAT_MODEL` pour la génération et `EMBED_MODEL` pour les embeddings, parmi
tout ce que sert Ollama. Changer le modèle d'embedding reconstruit l'index
automatiquement.
</details>

<details>
<summary><b>Quel est le coût d'exploitation ?</b></summary>

<br/>

Aucun au-delà du matériel : modèles à poids ouverts et aucune API payante. La
licence est l'AGPL-3.0, voir [Licence](#licence).
</details>

<details>
<summary><b>Et sur Windows ou Linux ?</b></summary>

<br/>

Le système vise macOS, où le GPU Metal impose qu'Ollama tourne nativement. Sur un
serveur Linux, l'architecture Docker se transpose directement, avec Ollama sur
GPU NVIDIA et une surveillance par inotify, mais cette configuration n'est pas
testée ici.
</details>

---

<a id="roadmap"></a>

## Feuille de route

Il s'agit d'un prototype abouti plutôt que d'un produit multi-postes. Par ordre
approximatif de proximité :

- **Authentification.** Un fournisseur d'identité standard (OIDC/SSO) avant toute
  exposition réseau.
- **Traçabilité.** Journaliser quelle version du corpus et quelles sources ont
  produit chaque réponse, horodatées. Nécessaire à la documentation du rôle de
  l'IA qu'impose l'IA Act pour les usages à risque (échéance août 2026).
- **Validation humaine explicite.** Un état « validé par un avocat » sur chaque
  échange, avant export ou versement au dossier client.
- **OCR renforcé.** Pré-traitement d'image (déskew, binarisation) pour les scans
  de mauvaise qualité.
- **Reranking, optionnel.** Un cross-encoder ordonnerait plus finement les
  résultats des questions longues. Différé : cela réintroduirait torch (environ
  4 Go) et un second runtime, et
  [`bge-m3` sépare déjà nettement](#embeddings). À reconsidérer si des passages
  mal classés apparaissent à l'usage.
- **Exploitation multi-utilisateurs.** PostgreSQL gère déjà la concurrence ;
  restent l'isolation des données par utilisateur et la mise à l'échelle de
  l'inférence. Ollama sérialise les générations, ce qui suppose plusieurs
  instances ou GPU, et un `OLLAMA_HOST` dédié à l'indexation.

**Sauvegarde.** Tout l'état persistant réside dans une base unique : un `pg_dump`
du volume `pg_data` suffit. Les PDF et Word sources restent la référence, et une
base perdue se reconstruit par réindexation.

---

<a id="licence"></a>

## Licence

**[GNU Affero General Public License v3.0](LICENSE).** Logiciel libre : il peut
être utilisé à toutes fins, étudié, modifié et redistribué, y compris
commercialement.

La condition est la réciprocité. Une version modifiée qui est distribuée doit
être publiée sous AGPL à son tour. La clause Affero étend cette obligation à
l'usage en réseau : **une version modifiée exploitée comme service accessible à
des tiers doit en mettre le source à la disposition de ces utilisateurs**, quand
bien même aucune copie ne serait distribuée. C'est l'article 13, et c'est la
raison de préférer l'AGPL à la GPL simple. Un outil dont l'argument central est
d'être auditable ne devrait pas pouvoir être forké en produit hébergé fermé.

Copyright (c) 2026 ppgranger. Ce programme est distribué sans aucune garantie ;
voir les articles 15 et 16 de la [LICENSE](LICENSE).

---

<sub>**Sujets :** assistant juridique IA · logiciel IA juridique · IA pour
cabinets d'avocats · LLM privé · LLM local · IA souveraine · IA on-premise ·
recherche juridique · RAG juridique · droit français · Légifrance ·
jurisprudence · code civil · code pénal · analyse de pièces · legaltech ·
secret professionnel · confidentialité client · RGPD · IA Act · OCR · Ollama ·
Mistral · pgvector · PostgreSQL · FastAPI · macOS · Apple Silicon · logiciel
libre · open source · AGPL</sub>

<a href="#top">Revenir en haut</a>
