<a id="top"></a>

# local-legal: private AI legal research and case-file analysis, running entirely on your own hardware

**Open-source retrieval-augmented AI for law firms. It reads the documents in a matter, answers questions with citations down to the page, and sends nothing off the machine.**

Français : [README.fr.md](README.fr.md) · Companion project: [local-legal-ref](https://github.com/ppgranger/local-legal-ref)

![Runs entirely on your own machine, with no cloud service involved](https://img.shields.io/badge/100%25-local-2ea44f?style=for-the-badge)
![No cloud: case documents are never sent to a third party](https://img.shields.io/badge/cloud-none-1f2a44?style=for-the-badge)
![Legal professional privilege preserved by design](https://img.shields.io/badge/privilege-preserved-6b46c1?style=for-the-badge)

![Licensed under the GNU Affero General Public License version 3](https://img.shields.io/badge/licence-AGPL--3.0-blue)
![100 automated tests passing](https://img.shields.io/badge/tests-100%20passing-brightgreen)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab)
![FastAPI async backend](https://img.shields.io/badge/FastAPI-async-009688)
![PostgreSQL 16 with the pgvector extension](https://img.shields.io/badge/PostgreSQL-16%20+%20pgvector-336791)
![Ollama accelerated by the Apple Metal GPU](https://img.shields.io/badge/Ollama-Metal%20GPU-black)

---

![The local-legal interface: a legal question answered from indexed case documents, with clickable sources and an independent verifier that has flagged the answer as unsupported](docs/screenshots/conversation.png)

*An answer grounded in the selected matter, sourced document by document, and
audited by a second model. In this instance the verifier withheld approval: the
retrieved extracts do not support the conclusion, and the interface reports that
rather than presenting the answer as settled.*

---

## Overview

local-legal is a retrieval-augmented assistant for legal practitioners. A matter
is linked to a folder of documents (PDFs, Word files, scans); questions are asked
in natural language; answers are returned with every assertion tied to a source,
and each citation opens the original document at the relevant page.

Every component runs locally: the language model, the embeddings, the vector
store and the conversation history. There is no API key, no account, no
telemetry, and no outbound request unless web search is explicitly enabled.

That constraint is the design premise rather than a limitation. Case documents
are covered by legal professional privilege, and entrusting them to a hosted
service, however well secured, transfers custody of privileged material to a
third party. local-legal inverts the arrangement: the model is brought to the
documents, and the documents stay where they are.

> [!CAUTION]
> ### Please read before use
>
> **local-legal is a technical proof of concept. It is not a legal product and
> does not constitute legal advice.**
>
> **It does not replace the judgement of a qualified legal professional.** Its
> output is a summary produced by a language model, and may be inaccurate,
> incomplete, out of date, or based on a misread source. Critically, an incorrect
> answer is presented in the same measured, properly cited form as a correct one,
> and cannot reliably be distinguished from it by reading the output alone. Every
> answer must be verified against the sources it cites.
>
> **No liability is accepted for any error**, whether an incorrect statement, an
> omitted exception, a superseded provision, an inaccurate citation, or any act
> or omission founded upon one. Nothing here creates a lawyer-client relationship
> with the author or engages the author's professional responsibility.
>
> **If you have a legal question, consult a qualified lawyer.**

---

## Contents

[Capabilities](#features) · [Indexing and retrieval pipeline](#pipeline) ·
[Hybrid retrieval](#retrieval) · [Selecting the embedding model](#embeddings) ·
[The verification pass](#verification) · [Architecture](#architecture) ·
[Hardware requirements](#hardware) · [Installation](#install) ·
[French legal corpus](#legifrance) · [Configuration](#configuration) ·
[Development](#development) · [FAQ](#faq) · [Roadmap](#roadmap) ·
[Licence](#licence)

---

<a id="features"></a>

## Capabilities

**Answers grounded in the documents of a matter.** Questions are answered only
from the material retrieved for the matters selected, with each assertion
attached to its source. Citations open the originating PDF at the relevant page,
so verification is a single click rather than an act of faith.

**Independent verification of every answer.** Once drafted, an answer is re-read
by a separate model against the same retrieved passages, which identifies claims
the sources do not support. Flagged answers are revised before delivery, and the
verdict is displayed alongside the result.

**Continuous indexing.** Linking a matter to a folder extracts, chunks, embeds
and indexes its contents. Scanned PDFs are processed through OCR. A file watcher
picks up documents added or amended subsequently.

**Explicit scoping per matter.** Nothing is searched unless it has been selected.
There is no implicit "search everything" mode, which in a professional practice
would risk surfacing another client's file.

**French statute and case law, also held locally.** An optional companion
service, [local-legal-ref](https://github.com/ppgranger/local-legal-ref), serves
the public French legal corpus (codes and court decisions from the DILA open
data) over a local REST API. Provisions are returned with their date of force,
which is what distinguishes article 1382 from its successor, article 1240. See
[French legal corpus](#legifrance).

**Optional web search.** Disabled by default. When enabled, only the question is
transmitted, never document content, and the interface states this explicitly.

![Selecting which legal source to search: the picker lists only the codes and case-law databases whose vector index is complete](docs/screenshots/sources.png)

*Sources are selected deliberately. The Légifrance picker lists only fully
indexed material, so a partially built index cannot be queried inadvertently.*

---

<a id="pipeline"></a>

## Indexing and retrieval pipeline

Every stage runs locally, and each degrades predictably if the next is
unavailable.

```mermaid
flowchart LR
    Q["Question"] --> E["Embedding<br/>bge-m3 · Metal GPU"]
    E --> S["Hybrid search<br/>pgvector HNSW + tsvector/GIN"]
    S --> C["Context<br/>documents + matter memo<br/>+ Légifrance / web if enabled"]
    C --> G["Drafting<br/>mistral-small3.2<br/>reasoning + sourced answer"]
    G --> V["Verification<br/>independent adversarial pass"]
    V -->|APPROVED| R["Answer displayed<br/>+ verdict + clickable sources"]
    V -->|REVISE| W["Rewrite,<br/>then re-audit"]
    W --> V
    V -->|REJECT| R
```

Indexing runs upstream, triggered by the folder watcher:

1. **Extraction.** PDF (native text, or Tesseract OCR for scans), `.docx`,
   `.txt`, `.md`. Page offsets are retained so that citations resolve to the
   correct page.
2. **Structure-aware chunking.** Text is divided at natural boundaries
   (`Article`, `Considérant`, `Attendu que`, `Sur le … moyen`,
   `PAR CES MOTIFS`). A short article is preserved intact; only oversized blocks
   fall back to a sliding window.
3. **Embedding.** Each chunk is encoded by `bge-m3` (1024 dimensions) through
   Ollama, on the GPU, with bounded parallelism.
4. **Storage.** PostgreSQL with pgvector, behind a cosine HNSW index.

---

<a id="retrieval"></a>

## Hybrid retrieval

Retrieval combines a vector channel and a lexical channel, merged by reciprocal
rank fusion.

The vector channel recovers passages expressing the same idea in different words.
The lexical channel (`tsvector`/GIN) recovers what embeddings cannot see: docket
numbers, ECLI identifiers, article numbers, proper nouns. Neither is sufficient
alone, and their blind spots are close to complementary.

A full match, meaning a passage containing every term of the query, is promoted
above the fusion. This corrects a known weakness of reciprocal rank fusion, in
which a passage surfaced by a single channel is diluted. That is precisely the
position of an exact identifier, which the vector channel cannot see by
construction.

### A practitioner's question is not a search-engine query

The lexical channel of the reference service originally required every term of
the question to be present simultaneously. The query *"quelle est la durée
maximum de la garde à vue en cas de terrorisme"* was reduced to

```
'quel' & 'dur' & 'maximum' & 'gard' & 'vu' & 'cas' & 'terror'
```

and matched no provision of the Code de procédure pénale whatsoever. The words
*quelle* and *cas* are not French stop words, and were therefore required like
any other. The consequence was that the lexical channel, which is the one that
ranks the governing provision first, fell silent on any question phrased in
ordinary language, leaving only the vector channel, which answered within the
correct subject area but on the wrong point of law.

| Extracts received by the model | |
|---|---|
| **Before** | 706-25-24 · 706-25-23 · D32-21 · 706-25-26 · D142-1, all concerning post-conviction preventive measures, none on the point at issue |
| **After** | 706-25-23 · R40-27 · **63** · 706-25-24 · **706-88**, the ordinary custody limits together with the terrorism regime |

Terms are now combined with OR, but only as a fallback where the conjunctive
query returns nothing. Applied unconditionally, OR fills the lexical channel with
weak matches that carry the same weight in the fusion as a correct result from
the vector channel. Measured across 15 questions with a known governing
provision, at the operative limit of five extracts, the target appears in
**10 of 15** cases with AND alone, **11 of 15** with OR applied throughout, and
**12 of 15** with OR as a fallback. Applied unconditionally, OR also loses
article 63-1 on the right to silence, which the conjunctive query ranked first.

No rewriting of the question is required. The obstacle was never how the question
was phrased.

---

<a id="embeddings"></a>

## Selecting the embedding model

The vector channel is only as good as its encoder, so the selection was measured
rather than inherited from a general-purpose leaderboard. Identical corpus of
1119 chunks, identical set of 30 practitioner questions across five judgments,
identical ranking code; only the encoder varies.

| Model | Params | Dim | P@5 | P@10 | MRR | Relevant / off-topic gap | Top score on a question with **no answer** |
|---|---:|---:|---:|---:|---:|---:|---:|
| `multilingual-e5-base` | 278M | 768 | 0.807 | 0.770 | 0.940 | 0.075 | 0.831 |
| `multilingual-e5-large` | 560M | 1024 | **0.867** | **0.807** | **0.950** | 0.076 | 0.819 |
| **`BAAI/bge-m3`** | 567M | 1024 | 0.853 | 0.790 | 0.946 | **0.262** | **0.445** |

On ranking quality, bge-m3 and e5-large are equivalent. A paired Wilcoxon test
across the 30 questions places e5-large ahead by 0.017 on P@10 at `p = 0.389`,
which is not significant, and the two agree on 22 of 30 questions. A comparison
with e5-base would not have been informative: it is half the size, and the
e5-large / e5-base difference is genuine (`p = 0.022`).

The decisive difference lies in the score scale. Presented with a question the
corpus cannot answer, such as the triennial review of commercial rent or
inheritance tax thresholds, E5 still returns 0.82, the value of a strong match.
bge-m3 returns 0.45. The margin between "the file contains the answer" and "the
file contains nothing" is 0.041 for E5 against 0.188 for bge-m3, approximately
4.6 times wider.

This is not a function of model size: e5-large exhibits the same compressed range
as e5-base (0.076 against 0.075). It is a characteristic of the E5 family, whose
contrastive training compresses the scale irrespective of parameter count. A
score that does not separate the relevant from the irrelevant cannot support a
threshold, and in a system whose grounding guard must be able to report that
nothing was found, that is disqualifying.

Two practical consequences follow:

- **Ollama's quantisation is cost-free.** The `bge-m3` served by Ollama (GGUF
  F16) and `BAAI/bge-m3` in fp32 produce identical vectors: median cosine 1.0000
  (minimum 0.9998) chunk by chunk, and the same leading passage in 30 cases out
  of 30. Changing runtime would require no reindexing.
- **No prefix handling.** E5 expects `query: ` and `passage: ` asymmetrically;
  transposing them raises no error and silently degrades recall. bge-m3 expects
  none.

**Limitations of this benchmark.** Ground truth is established at document level
rather than passage level, so a chunk from the correct judgment is not
necessarily relevant and the P@k figures are optimistic, equally for all three
models. The corpus consisted of ECHR case law rather than codes or statutory
instruments. And it measures the vector channel in isolation: in production the
hybrid fusion alters the outcome, and it is the fusion that recovers the exact
references none of the three models retrieve.

---

<a id="verification"></a>

## The verification pass

Citing sources is not in itself a guarantee that a source supports the assertion
attributed to it, which is the risk that matters in legal work: a fabricated
judgment, a misnumbered provision, a conclusion the document does not sustain.

Three layers address it.

```mermaid
flowchart TB
    A["Draft answer"] --> B{"Were any<br/>documents retrieved?"}
    B -->|no| WARN1["Warning: answer not grounded in the matter"]
    B -->|yes| C{"Does the answer<br/>cite a source?"}
    C -->|no| WARN2["Warning: assertion may be unsupported"]
    C -->|yes| D["Verifier<br/>'every claim is false until<br/>an extract establishes it'"]
    D --> E{"Verdict"}
    E -->|APPROVED| OK["Answer displayed"]
    E -->|REVISE| FIX["Reviser rewrites,<br/>then re-audit"]
    FIX --> D
    E -->|REJECT| SHOW["Answer displayed<br/>with defects listed"]
```

1. **Grounding guard.** If retrieval returns nothing, or the model answers
   without citing anything, a warning is raised immediately.
2. **Independent verifier.** A second model call with an adversarial system
   prompt ("every claim is false until an extract establishes it") receives
   exactly the same context as the drafter and returns a structured JSON verdict
   (`APPROVED`, `REVISE` or `REJECT`) listing defects and their severity.
3. **Revision loop.** An answer marked `REVISE` is rewritten by a reviser
   constrained strictly to the retrieved documents, then re-audited, up to
   `VERIFY_MAX_REVISIONS` rounds.

The verifier fails safe: on a parsing error or an exception it never defaults to
`APPROVED`, but reports that verification could not be completed.

Each answer costs one to three additional model calls. `VERIFY_ENABLED` disables
the pass where throughput is preferred.

---

<a id="architecture"></a>

## Architecture

```mermaid
flowchart LR
    subgraph HOST["macOS, native (Metal GPU)"]
        OLL["Ollama<br/>generation + embeddings"]
        FILES["Matter folders<br/>($HOME mounted)"]
    end
    subgraph DOCKER["Docker Compose"]
        BE["FastAPI backend<br/>RAG · watcher · OCR<br/>+ static frontend"]
        DB[("PostgreSQL + pgvector<br/>HNSW index")]
    end
    UI["Web interface<br/>chat + administration"] <--> BE
    BE <-->|host.docker.internal| OLL
    BE <--> DB
    BE -->|reads / watches| FILES
```

A single model runtime, and it runs natively. Ollama is the only component
requiring the Metal GPU, and it serves both generation and embeddings, so models
are managed, updated and monitored in one place.

| Component | Location | Role |
|---|---|---|
| **Ollama** | native | LLM (`mistral-small3.2`) and embeddings (`bge-m3`) on the GPU, 10 to 20 times CPU throughput. Reached over `host.docker.internal`. |
| **FastAPI backend** | Docker | Serves the frontend, performs indexing including OCR, watches folders. 532 MB image, no torch dependency. |
| **PostgreSQL + pgvector** | Docker | A single ACID database for all state: vectors (HNSW), matters, index state, conversations. |

Three deliberate engineering decisions:

- **Folder watching uses polling** within the container (`WATCH_MODE=polling`,
  approximately 15 seconds) rather than filesystem events. This originates in
  host events not propagating into the container. On re-measurement they do
  propagate on current versions of Docker Desktop, so polling is now a
  conservative default rather than a necessity.
- **No frontend build step.** A static page served by the backend
  (`index.html`, `styles.css`, `render.js`, `app.js`). `marked` and `DOMPurify`
  are vendored locally, so the interface issues no network requests and operates
  offline.
- **Embedding-model consistency is enforced.** The (model, dimension) pair is
  recorded in the database. Should it change at startup, the index is purged and
  rebuilt automatically, since two models do not share a vector space and mixing
  them would corrupt retrieval without any visible symptom.

---

<a id="hardware"></a>

## Hardware requirements

The binding constraint is memory. The default generation model is a 24-billion
parameter Mistral quantised to Q4_K_M, occupying 15 GB that must remain resident
throughout use.

| | Minimum | Recommended |
|---|---|---|
| Machine | Apple Silicon Mac (M1 or later) | M1 Pro/Max or later |
| Unified memory | 16 GB, with a smaller generation model | **32 GB** |
| Free disk | approximately 35 GB | 50 GB or more |

**Why Apple Silicon.** Ollama runs natively on the host in order to reach the
Metal GPU, which Docker Desktop does not expose to a container. On an Intel Mac
the system remains functional, but generation falls back to CPU and becomes
materially slower. Linux with an NVIDIA GPU is not supported as configured,
although nothing in the design precludes it.

**Why 32 GB.** macOS caps the GPU working set at approximately 75% of physical
memory, around 24 GB on a 32 GB machine. The 15 GB model and its KV cache fit
within that with margin. At 16 GB the cap falls to approximately 12 GB and the
default model does not fit; `CHAT_MODEL` should then be set to a smaller model
(`ministral-3:8b`, `mistral:7b`), with a corresponding reduction in reasoning
quality.

**Disk requirements**, as measured:

```
mistral-small3.2  Q4_K_M      15 GB    generation + verification
bge-m3                       1.2 GB    embeddings
backend image                532 MB    no torch; Ollama serves every model
pgvector/pgvector:pg16       640 MB
PostgreSQL data                        grows with the corpus
```

The optional Légifrance service is separate and substantially larger: its
database occupies **22 GB** on the reference machine, with seven codes and one
case-law source indexed. It may be omitted where only a firm's own documents are
required.

---

<a id="install"></a>

## Installation

**Prerequisites:** [Docker Desktop](https://www.docker.com/products/docker-desktop/)
and [Ollama](https://ollama.com). Ollama must run natively, not in a container.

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

`install.command` performs the same sequence from a double-click, verifying
prerequisites as it proceeds.

OCR (Tesseract with French language data, together with Poppler) is included in
the backend image; nothing is required on the host.

**First run.** The database starts empty. No sample corpus and no demonstration
matter are shipped: the first matter is the one created by linking a folder.

---

<a id="legifrance"></a>

## French legal corpus

[local-legal-ref](https://github.com/ppgranger/local-legal-ref) is a separate
project that ingests the DILA open-data releases of French law and exposes them
over a local REST API. local-legal communicates with it over HTTP and never
accesses its database or its models. The corpus is public law, so no confidential
material is involved, but it remains local regardless.

Two design decisions merit explanation.

**Only fully indexed sources are offered.** Vector indexing proceeds code by code
and takes considerable time, so the picker lists a code only once its index is
complete. Material that cannot be searched properly cannot be selected, which is
what allows retrieval to be unconditionally hybrid with no mode to configure. A
code absent from the list is not defective; it is not yet ready. Seven codes are
currently complete, including the Code civil, the Code pénal, the Code de
procédure pénale and the Code du travail.

**Every search is bounded to the law in force.** Without that bound the DILA
corpus also returns law that has been enacted but is not yet applicable. Measured
on the notification of the right to silence in police custody, the three leading
results derived from the November 2025 recodification of the Code de procédure
pénale, which takes effect on 1 January 2029: pertinent in substance, but not the
applicable law. With the bound, article 63-1 is returned first. A deferred repeal
is deliberately retained, since such a provision remains in force today. A
specific date may also be supplied, to establish the state of the law at the time
of the events.

---

<a id="configuration"></a>

## Configuration

All configuration is read in [`backend/config.py`](backend/config.py) and may be
overridden through `.env` (see [`.env.example`](.env.example)) or
`docker-compose.yml`.

| Variable | Default | Purpose |
|---|---|---|
| `CHAT_MODEL` | `mistral-small3.2` | Generation and verification |
| `EMBED_MODEL` | `bge-m3` | Embeddings. Changing it purges and rebuilds the vector index |
| `EMBED_DIM` | `1024` | Must correspond to the model |
| `LOCAL_LEGAL_ROOT` | _(empty)_ | Restricts which folders may be indexed |
| `VERIFY_ENABLED` | `true` | Set to `false` to trade the audit pass for throughput |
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
`--reload`, so editing a `.py` file restarts the process automatically and
editing the frontend requires only a browser refresh. A rebuild is necessary only
for `requirements.txt` or the Dockerfile.

Database integration tests are skipped where PostgreSQL is unreachable. Tests
exercising destructive paths, such as dropping the `chunks` table, run inside a
transaction that is always rolled back, so `pytest` cannot damage an existing
index.

---

<a id="faq"></a>

## FAQ

<details>
<summary><b>Do case documents genuinely never leave the machine?</b></summary>

<br/>

Yes. The model, the embeddings, the vector store and the history are all local.
The sole exception is web search, which is strictly opt-in: when enabled, only
the question is sent to DuckDuckGo, never document content, and the interface
states this.
</details>

<details>
<summary><b>Does it operate offline?</b></summary>

<br/>

Once installed, with Ollama models pulled and Docker images built, entirely so.
No network requests are issued in normal operation.
</details>

<details>
<summary><b>Can it fabricate case law?</b></summary>

<br/>

The risk is never nil with a language model. local-legal addresses it on three
fronts: the system prompt permits answering only from the supplied extracts, a
guard flags any unsourced answer, and an independent verifier audits every answer
against the documents before it is displayed ([details](#verification)). The
verdict is shown, and the output remains subject to professional validation.
</details>

<details>
<summary><b>Is this legal advice?</b></summary>

<br/>

No. It is a document analysis tool. It produces a sourced summary that a
qualified lawyer must verify and validate before any use.
</details>

<details>
<summary><b>What hardware is required?</b></summary>

<br/>

An Apple Silicon Mac with 32 GB of unified memory for the default 24B model. On a
smaller machine, set `CHAT_MODEL` to `ministral-3:8b` or `mistral:7b`. See
[Hardware requirements](#hardware).
</details>

<details>
<summary><b>Can the models be changed?</b></summary>

<br/>

Yes. `CHAT_MODEL` for generation and `EMBED_MODEL` for embeddings, using anything
Ollama serves. Changing the embedding model rebuilds the index automatically.
</details>

<details>
<summary><b>What does it cost to operate?</b></summary>

<br/>

Nothing beyond hardware: open-weight models and no paid API. The licence is the
AGPL-3.0, see [Licence](#licence).
</details>

<details>
<summary><b>Windows or Linux?</b></summary>

<br/>

The system targets macOS, where the Metal GPU requires Ollama to run natively. On
a Linux server the Docker architecture transposes directly, with Ollama on an
NVIDIA GPU and inotify-based watching, but that configuration is untested here.
</details>

---

<a id="roadmap"></a>

## Roadmap

This is a mature prototype rather than a multi-seat product. In approximate order
of proximity:

- **Authentication.** A standard identity provider (OIDC/SSO) before any network
  exposure.
- **Audit trail.** Logging which corpus version and which sources produced each
  answer, with timestamps. Required for the documentation of AI involvement that
  the EU AI Act mandates for high-risk uses (August 2026).
- **Explicit human sign-off.** A "validated by a lawyer" state on each exchange
  before export or filing to the client record.
- **Improved OCR.** Image preprocessing (deskew, binarisation) for poor-quality
  scans.
- **Reranking, optional.** A cross-encoder would order results on longer
  questions more finely. Deferred: it would reintroduce torch (approximately
  4 GB) and a second runtime, and
  [bge-m3 already separates cleanly](#embeddings). To be revisited should poorly
  ranked passages appear in practice.
- **Multi-user operation.** PostgreSQL already handles concurrency; what remains
  is per-user data isolation and inference scaling. Ollama serialises
  generations, so this entails several instances or GPUs, and a dedicated
  `OLLAMA_HOST` for indexing.

**Backups.** All persistent state resides in a single database, so a `pg_dump` of
the `pg_data` volume is sufficient. The source PDFs and Word files remain
authoritative: a lost database can be rebuilt by reindexing.

---

<a id="licence"></a>

## Licence

**[GNU Affero General Public License v3.0](LICENSE).** Free software: it may be
used for any purpose, studied, modified and redistributed, including
commercially.

The condition is reciprocity. A modified version that is distributed must be
released under the AGPL in turn. The Affero clause extends this to network use:
**a modified version operated as a service accessible to others over a network
must make its source available to those users**, notwithstanding that no copy is
distributed. That is section 13, and it is the reason for preferring the AGPL to
the plain GPL. A tool whose central claim is auditability should not be capable
of being forked into a closed hosted product.

Copyright (c) 2026 ppgranger. This program is distributed without any warranty;
see sections 15 and 16 of the [LICENSE](LICENSE).

---

<sub>**Topics:** AI legal assistant · legal AI software · AI for law firms ·
private LLM · local LLM · on-premise AI · self-hosted AI · legal research
software · legal RAG · retrieval augmented generation · French law · Légifrance ·
case law search · document review · e-discovery · legaltech · professional
privilege · client confidentiality · GDPR · AI Act · OCR · Ollama · Mistral ·
pgvector · PostgreSQL · FastAPI · macOS · Apple Silicon · open source · AGPL</sub>

<a href="#top">Back to top</a>
