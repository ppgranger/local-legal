<a id="top"></a>

# local-legal

**A legal assistant that reads your case files and never sends them anywhere.**

Français : [README.fr.md](README.fr.md)

---

local-legal is a retrieval-augmented assistant for lawyers. You point it at a
folder of case documents — PDFs, Word files, scans — and ask questions about
them in plain language. It answers with citations that link back to the exact
page of the exact document, and a second model audits every answer before you
see it.

The whole thing runs on your machine. The language model, the embeddings, the
vector database, the conversation history: all local. There is no API key to
paste, no account to create, no telemetry, and no request leaving the machine
unless you explicitly tick the optional web-search box.

That constraint is the point. A lawyer's files are covered by professional
privilege. Handing them to a hosted service — encrypted, GDPR-compliant, or
otherwise — means handing custody of privileged material to a third party. So
the model comes to the documents instead.

> [!IMPORTANT]
> **This is a technical proof of concept, not a legal product.**
>
> local-legal does not give legal advice and is not a substitute for a lawyer.
> Language models get things wrong, including in ways that read as confident and
> well-sourced. Every answer must be read, checked against the cited source, and
> validated by a qualified professional before it is relied on or acted upon.
> Nothing here creates a lawyer–client relationship, and the author accepts no
> liability for what is done with it. If you have a legal problem, consult a
> lawyer.

---

## Contents

[What it does](#features) · [How retrieval works](#retrieval) ·
[Hardware](#hardware) · [Install](#install) · [Légifrance](#legifrance) ·
[Configuration](#configuration) · [Development](#development) ·
[Licence](#licence)

---

<a id="features"></a>

## What it does

**Answers grounded in your documents.** Ask a question, tick the cases it should
search, and the answer comes back with every claim attached to a source. Each
citation opens the original PDF at the right page — the point is that you can
check it in one click, not that you take the model's word for it.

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

**French statute and case law, also local.** An optional companion service
([local-legal-ref](https://github.com/ppgranger/local-legal-ref)) serves the
public French legal corpus — codes and court decisions from the DILA open data —
over a local REST API. Articles come back with their date of force, so you can
see that article 1382 became 1240. See [Légifrance](#legifrance).

**Optional web search.** Off by default. When you turn it on, only your question
goes out — never document content — and the interface says so plainly.

---

<a id="retrieval"></a>

## How retrieval works

Retrieval is hybrid: a vector channel and a lexical channel, fused with
reciprocal rank fusion.

The vector channel finds passages that mean the same thing in different words.
The lexical channel (`tsvector`/GIN) finds the things embeddings are blind to:
docket numbers, ECLI identifiers, article numbers, proper nouns. Neither is
sufficient alone, and the failure modes are close to complementary.

The embedding model is `BAAI/bge-m3`, chosen after measuring it against
`multilingual-e5-base` and `-large` on 30 questions over 1119 real chunks.
Ranking quality was a tie with e5-large (P@10 differed by 0.017 in bge-m3's
favour, Wilcoxon p=0.389 — not significant). What separated them was the score
scale: a question with no answer in the corpus scores 0.45 with bge-m3 and 0.82
with the E5 family, whose contrastive training compresses the range regardless
of model size. A score that cannot tell relevant from irrelevant cannot support
a threshold, and the grounding guard has to be able to say "I found nothing".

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
| Free disk | ~35 GB | 50 GB+ |

**Why Apple Silicon.** Ollama runs natively on the host so it can use the Metal
GPU; Docker Desktop does not pass the GPU through to a container. On an Intel
Mac everything still works, but generation falls back to CPU and becomes slow
enough to be unpleasant. Linux with an NVIDIA GPU is not supported out of the
box, though nothing in the design prevents it.

**Why 32 GB.** macOS caps the GPU working set at roughly 75% of physical memory
— about 24 GB on a 32 GB machine. The 15 GB model plus its KV cache fits there
with room to spare. On 16 GB the cap is ~12 GB and the default model does not
fit; set `CHAT_MODEL` to something smaller (`ministral-3:8b`, `mistral:7b`) and
expect weaker reasoning.

**Disk breakdown**, measured:

```
mistral-small3.2  Q4_K_M      15 GB    chat + verification
bge-m3                       1.2 GB    embeddings
backend image                532 MB    no torch — Ollama serves every model
pgvector/pgvector:pg16       640 MB
Postgres data                          grows with your corpus
```

The optional Légifrance service is separate and much larger: its database is
**22 GB** on this machine with seven codes and one case-law fond indexed. Skip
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

OCR (Tesseract with French data, plus Poppler) ships inside the backend image —
nothing to install on the host.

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
involved — but it stays local anyway.

Two design decisions are worth knowing about.

**Only fully indexed sources are offered.** Vector indexing is per-code and
takes a long time, so the picker lists a code only once its index is complete.
Anything you cannot search properly, you cannot select — which is why the search
can be unconditionally hybrid with no mode to configure. A code missing from the
list is not broken; it is not ready yet.

**Every search is pinned to the law in force today.** Without that bound the
DILA corpus also returns law that has been enacted but is not yet applicable.
Measured on "notification of the right to remain silent in police custody": the
top three hits came from the November 2025 recodification of the Code of
Criminal Procedure, which takes effect on 1 January 2029. Relevant, and wrong.
With the bound, article 63-1 — the text that actually applies — comes first. A
deferred repeal is deliberately kept: that text still applies today. You can
also ask for a specific date, to see the law as it stood at the time of the
facts.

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

<a id="licence"></a>

## Licence

[PolyForm Noncommercial 1.0.0](LICENSE). You may use, modify and share this
freely for noncommercial purposes — personal use, study, research, non-profits,
public institutions. Commercial use is not granted; if you want it, open an
issue.

Note that this is **source-available, not open source** in the OSI sense: a
licence that restricts the field of use does not meet that definition. The
source is there to be read, audited and run — which for a tool handling
privileged material is the property that matters.
