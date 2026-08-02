<a id="top"></a>

# local-legal: a private AI legal assistant that runs on your own machine

**Retrieval-augmented AI for law firms. It reads your case files, answers with citations down to the page, and nothing ever leaves your computer.**

Français : [README.fr.md](README.fr.md) · Companion project: [local-legal-ref](https://github.com/ppgranger/local-legal-ref)

![Runs entirely on your own machine, no cloud service involved](https://img.shields.io/badge/100%25-local-2ea44f?style=for-the-badge)
![No cloud: case documents are never sent to a third party](https://img.shields.io/badge/cloud-none-1f2a44?style=for-the-badge)
![Legal professional privilege preserved by design](https://img.shields.io/badge/privilege-preserved-6b46c1?style=for-the-badge)

![Licence restricted to French lawyers and trainee lawyers](https://img.shields.io/badge/licence-French%20lawyers%20only-critical)
![100 automated tests passing](https://img.shields.io/badge/tests-100%20passing-brightgreen)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab)
![FastAPI async backend](https://img.shields.io/badge/FastAPI-async-009688)
![PostgreSQL 16 with the pgvector extension](https://img.shields.io/badge/PostgreSQL-16%20+%20pgvector-336791)
![Ollama accelerated by the Apple Metal GPU](https://img.shields.io/badge/Ollama-Metal%20GPU-black)

---

![The local-legal interface: a legal question answered from indexed case documents, with clickable sources and an independent verifier that has flagged the answer as unsupported](docs/screenshots/conversation.png)

*An answer grounded in the selected case file, sourced document by document, and audited by a second model. Here the verifier rejected it: the extracts genuinely do not support the conclusion, and it says so instead of sounding confident.*

---

local-legal is a retrieval-augmented assistant for lawyers. You point it at a
folder of case documents (PDFs, Word files, scans) and ask questions about them
in plain language. It answers with citations that link back to the exact page of
the exact document, and a second model audits every answer before you see it.

The whole thing runs on your machine. The language model, the embeddings, the
vector database, the conversation history: all local. There is no API key to
paste, no account to create, no telemetry, and no request leaving the machine
unless you explicitly tick the optional web-search box.

That constraint is the point. A lawyer's files are covered by professional
privilege. Handing them to a hosted service, encrypted or GDPR-compliant or
otherwise, means handing custody of privileged material to a third party. So the
model comes to the documents instead.

> [!CAUTION]
> ## Read this before anything else
>
> **This is a technical proof of concept. It is not a legal product, and it does
> not give legal advice.**
>
> **Using it never replaces a qualified legal professional.** Whatever it
> produces is a summary written by a language model. It can be wrong,
> incomplete, out of date, or built on a source it misread, and it will say so in
> exactly the same confident, neatly cited tone it uses when it is right. There
> is no reliable way to tell the two apart by reading the output alone. Every
> answer has to be checked against the sources it cites, and the judgement stays
> with a professional.
>
> **No liability is accepted for any error.** Not for a wrong answer, a missing
> exception, a superseded article, an invented citation, or anything done or not
> done on the strength of one. Nothing here creates a lawyer-client relationship
> with the author, and it does not engage the author's professional
> responsibility.
>
> **If you have a legal problem, consult a lawyer.**
>
> **Who may use this.** The licence is restricted to French *avocats* and
> trainee lawyers, for their own studies and their own matters. Resale,
> commercial exploitation, redistribution and reuse are prohibited. See
> [Licence](#licence).

---

## Contents

[What it does](#features) · [The pipeline](#pipeline) ·
[How retrieval works](#retrieval) · [Choosing the embedding model](#embeddings) ·
[The verification pass](#verification) · [Architecture](#architecture) ·
[Hardware](#hardware) · [Install](#install) · [Légifrance](#legifrance) ·
[Configuration](#configuration) · [Development](#development) ·
[FAQ](#faq) · [Roadmap](#roadmap) · [Licence](#licence)

---

<a id="features"></a>

## What it does

**Answers grounded in your documents.** Ask a question, tick the cases it should
search, and the answer comes back with every claim attached to a source. Each
citation opens the original PDF at the right page, so you can check it in one
click rather than taking the model's word for it.

**A second model audits the first.** Once an answer is drafted, a separate pass
re-reads it against the retrieved passages and looks for claims the sources do
not support. If it finds one, the answer is revised before it reaches you, and
the verdict is shown. It is an adversarial check, not a rubber stamp.

**Documents are indexed as they change.** Point a case at a folder and the
contents are extracted, chunked along legal structure, embedded and indexed.
Scanned PDFs go through OCR. A watcher picks up files you add or edit later.

**Per-case scoping.** Nothing is searched unless you tick it. There is no
"search everything" default, because in a law firm that would mean surfacing
another client's file.

**French statute and case law, also local.** An optional companion service,
[local-legal-ref](https://github.com/ppgranger/local-legal-ref), serves the
public French legal corpus (codes and court decisions from the DILA open data)
over a local REST API. Articles come back with their date of force, so you can
see that article 1382 became 1240. See [Légifrance](#legifrance).

**Optional web search.** Off by default. When you turn it on, only your question
goes out, never document content, and the interface says so plainly.

![Choosing which legal source to search: the picker lists only the codes and case-law databases whose vector index is complete](docs/screenshots/sources.png)

*Sources are chosen explicitly. The Légifrance picker lists only what is fully
indexed, so a half-built index can never be queried by accident.*

---

<a id="pipeline"></a>

## The pipeline

Every stage is local, and every stage degrades cleanly if the next one is
unavailable.

```mermaid
flowchart LR
    Q["Question"] --> E["Embedding<br/>bge-m3 · Metal GPU"]
    E --> S["Hybrid search<br/>pgvector HNSW + tsvector/GIN"]
    S --> C["Context<br/>documents + case memo<br/>+ Légifrance / web if enabled"]
    C --> G["Drafting<br/>mistral-small3.2<br/>reasoning + sourced answer"]
    G --> V["Verification<br/>separate adversarial pass"]
    V -->|APPROVED| R["Answer shown<br/>+ verdict + clickable sources"]
    V -->|REVISE| W["Rewrite,<br/>then audit again"]
    W --> V
    V -->|REJECT| R
```

Indexing happens upstream, triggered by the folder watcher:

1. **Extraction.** PDF (native text, or Tesseract OCR for scans), `.docx`,
   `.txt`, `.md`. Page offsets are kept so citations can link to the right page.
2. **Legal-aware chunking.** Text is cut at natural boundaries (`Article`,
   `Considérant`, `Attendu que`, `Sur le … moyen`, `PAR CES MOTIFS`). A short
   article stays whole; only oversized blocks fall back to a sliding window.
3. **Embedding.** Each chunk goes through `bge-m3` (1024 dimensions) via Ollama,
   on the GPU, with bounded parallelism.
4. **Storage.** PostgreSQL/pgvector, with a cosine HNSW index.

---

<a id="retrieval"></a>

## How retrieval works

Retrieval is hybrid: a vector channel and a lexical channel, fused with
reciprocal rank fusion.

The vector channel finds passages that mean the same thing in different words.
The lexical channel (`tsvector`/GIN) finds the things embeddings are blind to:
docket numbers, ECLI identifiers, article numbers, proper nouns. Neither is
sufficient alone, and the failure modes are close to complementary.

---

<a id="embeddings"></a>

## Choosing the embedding model

The vector channel is only as good as its encoder, so the choice was measured
rather than inherited from a generic leaderboard. Same 1119 chunks, same 30
lawyer questions spread over five judgments, same ranking code, only the encoder
changes.

| Model | Params | Dim | P@5 | P@10 | MRR | Relevant / off-topic gap | Top score on a question with **no answer** |
|---|---:|---:|---:|---:|---:|---:|---:|
| `multilingual-e5-base` | 278M | 768 | 0.807 | 0.770 | 0.940 | 0.075 | 0.831 |
| `multilingual-e5-large` | 560M | 1024 | **0.867** | **0.807** | **0.950** | 0.076 | 0.819 |
| **`BAAI/bge-m3`** | 567M | 1024 | 0.853 | 0.790 | 0.946 | **0.262** | **0.445** |

On ranking quality, bge-m3 and e5-large are tied. A paired Wilcoxon test over the
30 questions puts e5-large ahead by 0.017 on P@10 with `p = 0.389`, which is not
significant, and the two agree on 22 questions out of 30. Comparing bge-m3 to
e5-base would have been unfair anyway: half the size, and the e5-large/e5-base
gap is real (`p = 0.022`).

What actually separates them is the score scale. Ask something the corpus has no
answer to, such as commercial lease rent review or inheritance tax bands, and E5
still returns 0.82, the score of a good hit. bge-m3 drops to 0.45. The margin
between "the file contains the answer" and "the file contains nothing" is 0.041
for E5 against 0.188 for bge-m3, about 4.6 times wider.

It is not a size problem: e5-large has the same squashed gap as e5-base (0.076
against 0.075). It is a family trait, since contrastive training compresses the
range whatever the parameter count. A score that cannot tell relevant from
off-topic cannot support a threshold, and in a tool whose grounding guard has to
be able to say "I found nothing", that is disqualifying.

Two practical consequences:

- **Ollama's quantisation is free.** The `bge-m3` Ollama serves (GGUF F16) and
  `BAAI/bge-m3` in fp32 produce the same vectors: median cosine 1.0000 (worst
  0.9998) chunk by chunk, and the same top passage 30 times out of 30. Switching
  runtime would need no reindexing.
- **No prefixes to get wrong.** E5 wants `query: ` and `passage: `,
  asymmetrically; swapping them raises no error and quietly degrades recall.
  bge-m3 wants none.

**What this bench does not prove.** Ground truth is at document level, not
passage level, so a chunk from the right judgment is not necessarily relevant and
the P@k numbers are optimistic, equally for all three. The corpus was ECHR case
law, not codes or statutory instruments. And it measures the vector channel
alone: in production the hybrid fusion changes the picture, and it is the fusion
that catches the exact references none of the three retrieve.

---

<a id="verification"></a>

## The verification pass

Plenty of assistants "cite sources". Nothing in that guarantees the source says
what the answer claims it says, which is the risk that matters in law: an
invented judgment, a misnumbered article, a conclusion the document does not
support.

There are three layers.

```mermaid
flowchart TB
    A["Draft answer"] --> B{"Were any<br/>documents found?"}
    B -->|no| WARN1["Warning: answer not grounded in the file"]
    B -->|yes| C{"Does the answer<br/>cite a source?"}
    C -->|no| WARN2["Warning: claim may be unsupported"]
    C -->|yes| D["Verifier agent<br/>'every claim is false until<br/>an extract proves it'"]
    D --> E{"Verdict"}
    E -->|APPROVED| OK["Answer shown"]
    E -->|REVISE| FIX["Reviser rewrites,<br/>then audit again"]
    FIX --> D
    E -->|REJECT| SHOW["Answer shown<br/>with defects listed"]
```

1. **Grounding guard.** If search returns nothing, or the model answers without
   citing anything, a warning appears immediately.
2. **Independent verifier.** A second model call with an adversarial system
   prompt ("every claim is false until an extract proves it") gets exactly the
   same context as the writer and returns a structured JSON verdict
   (`APPROVED`, `REVISE` or `REJECT`) listing defects and their severity.
3. **Revision loop.** Anything marked `REVISE` is rewritten by a reviser held
   strictly to the documents, then audited again, up to `VERIFY_MAX_REVISIONS`
   rounds.

The verifier fails safe: on a parse error or an exception it never defaults to
`APPROVED`, it reports that verification could not complete.

Each answer costs one to three extra model calls. Turn it off with
`VERIFY_ENABLED` if you would rather have the speed.

---

<a id="architecture"></a>

## Architecture

```mermaid
flowchart LR
    subgraph HOST["macOS, native (Metal GPU)"]
        OLL["Ollama<br/>generation + embeddings"]
        FILES["Case folders<br/>($HOME mounted)"]
    end
    subgraph DOCKER["Docker Compose"]
        BE["FastAPI backend<br/>RAG · watcher · OCR<br/>+ static frontend"]
        DB[("PostgreSQL + pgvector<br/>HNSW index")]
    end
    UI["Web UI<br/>chat + admin"] <--> BE
    BE <-->|host.docker.internal| OLL
    BE <--> DB
    BE -->|reads / watches| FILES
```

One model runtime, and it is native. Ollama is the only component that needs the
Metal GPU, and it serves both generation and embeddings, so there is a single
place to manage, update and watch models.

| Component | Where | Role |
|---|---|---|
| **Ollama** | native | LLM (`mistral-small3.2`) and embeddings (`bge-m3`) on the GPU, 10 to 20 times CPU speed. Reached over `host.docker.internal`. |
| **FastAPI backend** | Docker | Serves the frontend, indexes (OCR included), watches folders. ~530 MB image, no torch. |
| **PostgreSQL + pgvector** | Docker | One ACID database for all state: vectors (HNSW), cases, index state, conversations. |

A few deliberate choices:

- **Folder watching** uses polling in the container (`WATCH_MODE=polling`, ~15s)
  rather than filesystem events. That dates from host events not propagating
  into the container. Re-measured since, they do propagate on current Docker
  Desktop, so polling is now a conservative default rather than a necessity.
- **No frontend build step.** A static page served by the backend
  (`index.html`, `styles.css`, `render.js`, `app.js`). `marked` and `DOMPurify`
  are vendored locally, so the UI makes no network calls and works offline.
- **Embedding-model consistency.** The (model, dimension) pair is recorded in
  the database. If it changes at startup the index is wiped and rebuilt
  automatically, because two models do not share a vector space and mixing them
  would corrupt search silently.

---

<a id="hardware"></a>

## Hardware

The binding constraint is memory. The default chat model is a 24B-parameter
Mistral quantised to Q4_K_M, which is 15 GB that has to stay resident while you
use it.

| | Minimum | Comfortable |
|---|---|---|
| Machine | Apple Silicon Mac (M1 or later) | M1 Pro/Max or later |
| Unified memory | 16 GB, with a smaller chat model | **32 GB** |
| Free disk | ~35 GB | 50 GB or more |

**Why Apple Silicon.** Ollama runs natively on the host so it can use the Metal
GPU; Docker Desktop does not pass the GPU through to a container. On an Intel
Mac everything still works, but generation falls back to CPU and becomes slow
enough to be unpleasant. Linux with an NVIDIA GPU is not supported out of the
box, though nothing in the design prevents it.

**Why 32 GB.** macOS caps the GPU working set at roughly 75% of physical memory,
about 24 GB on a 32 GB machine. The 15 GB model plus its KV cache fits there
with room to spare. On 16 GB the cap is ~12 GB and the default model does not
fit; set `CHAT_MODEL` to something smaller (`ministral-3:8b`, `mistral:7b`) and
expect weaker reasoning.

**Disk breakdown**, measured:

```
mistral-small3.2  Q4_K_M      15 GB    chat + verification
bge-m3                       1.2 GB    embeddings
backend image                532 MB    no torch, Ollama serves every model
pgvector/pgvector:pg16       640 MB
Postgres data                          grows with your corpus
```

The optional Légifrance service is separate and much larger: its database is
**22 GB** on this machine with seven codes and one case-law source indexed. Skip
it if you only care about your own documents.

---

<a id="install"></a>

## Install

**Prerequisites:** [Docker Desktop](https://www.docker.com/products/docker-desktop/)
and [Ollama](https://ollama.com). Ollama must be native, not containerised.

```bash
brew install ollama
brew services start ollama

ollama pull mistral-small3.2      # generation and verification
ollama pull bge-m3                # embeddings

git clone https://github.com/ppgranger/local-legal.git
cd local-legal
docker compose up -d --build      # backend + PostgreSQL/pgvector

open http://localhost:8000
```

There is also `install.command`, a double-clickable script that does the same
thing and checks its prerequisites as it goes.

OCR (Tesseract with French data, plus Poppler) ships inside the backend image,
so there is nothing to install on the host.

**First run.** The database starts empty. local-legal ships no sample corpus and
no demo case; the first case is the one you create, by pointing it at a folder
on your machine.

---

<a id="legifrance"></a>

## Légifrance grounding

[local-legal-ref](https://github.com/ppgranger/local-legal-ref) is a separate
project that ingests the DILA open-data dumps of French law and exposes them
over a local REST API. local-legal talks to it over HTTP and never touches its
database or its models. The corpus is public law, so nothing confidential is
involved, but it stays local anyway.

Two design decisions are worth knowing about.

**Only fully indexed sources are offered.** Vector indexing is per-code and takes
a long time, so the picker lists a code only once its index is complete. Anything
you cannot search properly, you cannot select, which is why the search can be
unconditionally hybrid with no mode to configure. A code missing from the list is
not broken; it is not ready yet.

**Every search is pinned to the law in force today.** Without that bound the DILA
corpus also returns law that has been enacted but is not yet applicable. Measured
on "notification of the right to remain silent in police custody": the top three
hits came from the November 2025 recodification of the Code of Criminal
Procedure, which takes effect on 1 January 2029. Relevant, and wrong. With the
bound, article 63-1, the text that actually applies, comes first. A deferred
repeal is deliberately kept, since that text still applies today. You can also
ask for a specific date, to see the law as it stood at the time of the facts.

---

<a id="configuration"></a>

## Configuration

Everything is read in [`backend/config.py`](backend/config.py) and can be
overridden through `.env` (see [`.env.example`](.env.example)) or
`docker-compose.yml`.

| Variable | Default | What it does |
|---|---|---|
| `CHAT_MODEL` | `mistral-small3.2` | Generation and verification |
| `EMBED_MODEL` | `bge-m3` | Embeddings. Changing it wipes and rebuilds the vector index |
| `EMBED_DIM` | `1024` | Must match the model |
| `LOCAL_LEGAL_ROOT` | _(empty)_ | Restricts which folders can be indexed |
| `VERIFY_ENABLED` | `true` | Set to `false` to trade the audit pass for speed |
| `LEGALREF_URL` | `http://host.docker.internal:8001` | The Légifrance service |
| `LEGALREF_LIMIT` | `5` | Extracts added to the context per source |
| `CORS_ORIGINS` | _(empty)_ | Leave empty; the frontend is same-origin |

---

<a id="development"></a>

## Development

```bash
cd backend
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

pytest                                  # 100 tests
ruff check . && ruff format --check .
```

The backend source is bind-mounted into the container and uvicorn runs with
`--reload`, so editing a `.py` file restarts the process on its own and editing
the frontend only needs a browser refresh. A rebuild is only necessary for
`requirements.txt` or the Dockerfile.

Database integration tests are skipped when PostgreSQL is not reachable. The
tests that exercise destructive paths (dropping the `chunks` table) run inside a
transaction that is always rolled back, so `pytest` cannot damage your index.

---

<a id="faq"></a>

## FAQ

<details>
<summary><b>Do my files really never leave the machine?</b></summary>

<br/>

Yes. The model, the embeddings, the vector store and the history are all local.
The one exception is web search, which is strictly opt-in: when you tick it, only
your question goes to DuckDuckGo, never document content, and the interface says
so.
</details>

<details>
<summary><b>Does it work offline?</b></summary>

<br/>

Once installed, with Ollama models pulled and Docker images built, yes,
completely. There are no network calls in normal operation.
</details>

<details>
<summary><b>Can it invent case law?</b></summary>

<br/>

The risk is never zero with a language model. local-legal attacks it on three
fronts: the system prompt forbids answering from anything but the supplied
extracts, a guard flags any unsourced answer, and an independent verifier audits
every answer against the documents before it is shown
([details](#verification)). The verdict is displayed, and the whole thing remains
something a qualified professional has to validate.
</details>

<details>
<summary><b>Is this legal advice?</b></summary>

<br/>

No. It is a document analysis tool. It produces a sourced summary that a lawyer
must check and validate before any use.
</details>

<details>
<summary><b>What hardware do I need?</b></summary>

<br/>

An Apple Silicon Mac with 32 GB of unified memory for the default 24B model. On
something smaller, point `CHAT_MODEL` at `ministral-3:8b` or `mistral:7b`. See
[Hardware](#hardware).
</details>

<details>
<summary><b>Can I change models?</b></summary>

<br/>

Yes. `CHAT_MODEL` for generation, `EMBED_MODEL` for embeddings, anything Ollama
serves. Changing the embedding model rebuilds the index automatically and
cleanly.
</details>

<details>
<summary><b>What does it cost?</b></summary>

<br/>

Nothing to run: open-weight models, no paid API, your hardware is the only cost.
The licence is noncommercial though, so see [Licence](#licence).
</details>

<details>
<summary><b>Windows or Linux?</b></summary>

<br/>

It is built for macOS, where the Metal GPU means Ollama has to run natively. On a
Linux server the Docker architecture transposes directly (Ollama on an NVIDIA
GPU, inotify-based watching), but that path is untested here.
</details>

---

<a id="roadmap"></a>

## Roadmap

This is a solid prototype, not a multi-seat product. Roughly in order of
proximity:

- **Authentication.** Wire up a standard identity provider (OIDC/SSO) before
  exposing anything to a network.
- **Audit trail.** Log which corpus version and which sources produced each
  answer, timestamped. Needed for the documentation of AI involvement that the
  EU AI Act requires for high-risk uses (August 2026).
- **Explicit human sign-off.** A "validated by a lawyer" state on each exchange
  before export or filing to the client record.
- **Better OCR.** Image preprocessing (deskew, binarisation) for poor scans.
- **Reranking, optional.** A cross-encoder would order long-question results more
  finely. Left out for now: it would bring torch back (~4 GB) and a second
  runtime, and [bge-m3 already separates cleanly](#embeddings). Worth revisiting
  if badly ranked passages show up in practice.
- **Multi-user.** PostgreSQL already handles concurrency; what is missing is
  per-user data isolation and inference scaling. Ollama serialises generations,
  so this means several instances or GPUs, and a dedicated `OLLAMA_HOST` for
  indexing.

**Backups.** All persistent state lives in one database, so a `pg_dump` of the
`pg_data` volume is enough. The source PDFs and Word files remain the truth: a
lost database can be rebuilt by reindexing.

---

<a id="licence"></a>

## Licence

**[Custom licence, restricted to French lawyers and trainee lawyers](LICENSE).**
This is not open source, and not source-available in the usual sense either. It
restricts both who may use the software and what they may do with it.

**Who may use it.** Members of a French bar (*avocats*, including honorary
members and EU lawyers practising in France under their home title), trainee
lawyers enrolled at a CRFPA or an École des avocats, and practice entities for
matters handled by those lawyers. Nobody else, including for evaluation or
testing.

**What they may do.** Run it, copy it for their own use, and modify it, for their
own matters (paid practice included) and for their own studies, training or
research.

**What is prohibited.** Resale, rental, sublicensing or transfer. Commercial
exploitation of the software itself: offering it as a product, an online service,
a hosting or integration service, or bundling it into anything billed to a third
party. Redistribution or publication, including to a public repository. Reuse of
any part of the code in another project. Use as training or evaluation data for a
machine learning model.

The line between "commercial use is prohibited" and "you may use it in your paid
practice" is drawn deliberately: what is forbidden is selling the software or
access to it, not practising law with it.

The French text of the [LICENSE](LICENSE) file governs; an English translation
follows it for information. The licence is a bespoke instrument, so have it
reviewed before relying on its exact scope.

---

<sub>**Topics:** AI legal assistant · legal AI for lawyers · local LLM · private
LLM · on-premise AI · self-hosted AI · legal RAG · retrieval augmented generation
· French law · Légifrance · case law search · law firm software · legaltech ·
professional privilege · confidentiality · GDPR · document analysis · OCR ·
Ollama · Mistral · pgvector · PostgreSQL · FastAPI · macOS · Apple Silicon</sub>

<a href="#top">Back to top</a>
