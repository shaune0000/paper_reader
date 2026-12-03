# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Paper Reader is an automated system that fetches daily papers from Hugging Face, downloads PDFs, generates AI-powered summaries in Traditional Chinese (Taiwan usage), and posts them to Zulip for team discussion. It also provides a Q&A bot that can answer questions about papers using RAG (Retrieval-Augmented Generation) with FAISS vector embeddings.

## Key Commands

### Setup
```bash
pip install -r requirements.txt
```

### Running the System

**Daily paper monitoring (continuous mode)**:
```bash
python read_daily_papers.py            # Zulip 預設啟用
```

**Read papers from a JSON file**:
```bash
python read_paper.py --json_file <path_to_json>
```

**Disable Zulip posting** (使用 `--no-zulip`，不是 `--zulip False`):
```bash
python read_daily_papers.py --no-zulip
python read_paper.py --json_file <path> --no-zulip
```

### Running with Docker (production)

The service runs as a container instead of a `screen` session. Docker only runs the code: all data and
secrets stay in the project directory on the host and are mapped into `/app` by `docker-compose.yml`
(`papers.db`, `paper_pdf/`, `embedding_db/`, `md/`, `log/`, `huggingface_dailypaper/`, `.zuliprc` read-only, `.env` via `env_file`).
The image contains code only (see `.dockerignore`) and has the tiktoken encodings baked in, so it needs no download at runtime.

**Prerequisite**: `papers.db` and `.zuliprc` MUST already exist on the host. Their mounts use
`create_host_path: false`, so if one is missing `docker compose up` fails with "bind source path does not exist"
(without it, Docker would silently create a *directory* of that name). Only the file `papers.db` is mounted, not its
directory, so SQLite's rollback journal lives in the container layer — do not switch the DB to WAL mode.

The image sets `STOPSIGNAL SIGINT`: Python as PID 1 ignores SIGTERM, which made every `down`/redeploy end in SIGKILL
(possibly between posting to Zulip and writing the DB → duplicate post on restart). SIGINT hits the main loop's
`KeyboardInterrupt` handler and exits cleanly.

```bash
docker compose up -d --build          # build and start (restart: unless-stopped replaces screen)
docker compose logs -f                # follow stdout; app logs are also in ./log/
docker compose down                   # stop
git pull && docker compose up -d --build   # deploy new code
# one-off JSON run: the JSON file must live in a mapped directory, e.g. ./huggingface_dailypaper/
docker compose run --rm paper-reader python read_paper.py --json_file huggingface_dailypaper/<file>.json
```

**Migrating from screen**: stop the old process in its screen session first, then `docker compose up -d --build`.
Never run both at once — two instances would write the same SQLite DB and post every paper twice.

## Architecture

### Core Workflow
1. **Fetching** (`grab_huggingface.py`): Gets the daily papers list from the HTML page, enriches each paper via the official HF API
2. **Analysis** (`gpt4o_technical_analyst.py`): Uses gpt-6-luna with LangChain to generate structured summaries with specific Chinese academic tone (the filename predates the model switch)
3. **Storage** (`database.py`): SQLite database tracks processed papers, their status and retry counts
4. **Publishing** (`zulip_handler.py`): Posts summaries to Zulip and handles interactive Q&A via bot mentions

### Main Entry Points
- `read_daily_papers.py`: Continuous monitoring mode that checks Hugging Face periodically with random sleep intervals (30-60 minutes)
- `read_paper.py`: One-time processing of papers from a JSON file

### Data Flow
```
Hugging Face HTML (paper IDs) + HF API (metadata) → JSON →
per-paper PDF download → LangChain PDF processing → gpt-6-luna summarization →
Markdown formatting → Zulip posting + SQLite storage →
FAISS embeddings (for Q&A)
```

### Key Components

**grab_huggingface.py**:
- Fetches HTML from huggingface.co/papers and hashes it (SHA256) for the cache filename
- `extract_papers_from_html()`: Takes only the stable parts of the page — the `/papers/{id}` links in `<article><h3>`, plus comment counts
- `fetch_paper_metadata()`: Fills in title/authors/summary/upvotes/publishedAt and `project_page`/`github_repo` (from `projectPage`/`githubRepo`) from `https://huggingface.co/api/papers/{id}`. The page is SSR + client hydration, so authors and abstracts are largely absent from static HTML — do not go back to CSS-class selectors for those fields
- `parse_html_to_json()` is pure parsing; it does NOT download PDFs
- `resolve_project_links(paper, paper_id)`: for the JSON-file path; uses the entry's own `project_page`/`github_repo` if present, else queries the HF API. Returns `(None, None)` on any failure — missing links must never fail a paper. Only the HF API is trusted as a source (no scraping PDFs/abstracts for repo URLs)
- `download_pdf()`: retry logic (up to 10 retries), returns `''` on failure. Shared by both entry points

**gpt4o_technical_analyst.py**:
- LLM is `gpt-6-luna` (`pricing.LLM_MODEL`), a reasoning model: `ChatOpenAI` is built with `reasoning_effort='low'` and NO `temperature` (reasoning models may reject it; this is why `langchain-openai` must be >=0.3 — 0.2.x always sends temperature). Reasoning tokens are billed as output and are included in `completion_tokens`
- `load_paper()`: Uses PyPDFLoader + CharacterTextSplitter (1000 char chunks, 200 overlap). Returns `(texts, pages)` — `texts` is for embeddings, `pages` for summarization
- `sumarize_paper(docs, paper_title)`: Custom prompt for Taiwan academic style with structured output (標題, 短標題, 主題, 摘要, 分析, 結論). Papers over `MAX_CONTEXT_TOKENS` are condensed via map-reduce first
- `get_paper_embedding_db()`: Creates/loads FAISS vector stores in `./embedding_db/`; always returns a tuple
- `answer_question()`: RAG-based Q&A using similarity search
- All chains use LCEL (`prompt | llm | StrOutputParser()`), not the deprecated `load_*_chain` + `chain.run()`
- `sumarize_paper()` / `answer_question()` / `get_paper_embedding_db()` take an optional `usage_sink` list and append `pricing.Usage` records to it. LLM tokens come from `get_openai_callback()` (exact, covers the map phase's `batch()` threads); embedding tokens are counted with tiktoken `cl100k_base` because `OpenAIEmbeddings` reports no usage. In `sumarize_paper()` and `answer_question()` the LLM usage is appended in `finally`, so it is reported even when parsing fails — the money is already spent. `get_paper_embedding_db()` appends only after the embeddings are built; a build that fails partway records nothing

**database.py**:
- Context manager pattern for SQLite connections
- Schema: id, title, summary (JSON), link, pdf_link, local_pdf, zulip_topic, status, error_message, retry_count, timestamps
- `get_paper()` / `get_paper_by_zulip_topic()`: return dicts, not raw rows
- `should_skip_paper()`: the retry gate — skips completed papers and those past the retry limit
- `record_paper_failure()`: upserts a failed record and increments retry_count (papers are not in the DB before their first success, so a plain UPDATE would be a no-op)
- `usage_log` table: one row per OpenAI operation (`operation` = `summary` / `embedding` / `qa`) with tokens and `cost_usd` (NULL for models missing from the price table). It is created on demand by every reader/writer, because the Zulip thread may touch an old DB before `create_table()` runs
- `record_usages_safely()`: the only way callers write usage — it swallows every error so recording can never fail a summary or an answer
- `get_paper_summary_usage()`: per-paper totals of all summary attempts (including failed retries) plus embedding; a NULL cost makes that total unknown rather than silently smaller

**zulip_handler.py**:
- Background thread listens for bot mentions (`@_**PaperReaderBot` or `@**PaperReaderBot**`)
- Extracts questions from quote blocks; only the extracted question goes to the RAG chain, never the raw message
- `normalize_topic()`: topics MUST pass through this before being sent AND before being stored, otherwise Zulip's 60-char truncation breaks the topic → paper lookup
- Matches Zulip topic to paper, retrieves embedding DB, answers via RAG
- `answer_with_cost()`: answers, records embedding/qa usage (via `_record_usages()`, which also guards opening the DB connection), and appends the cost footer (本篇摘要 / 本次問答). Embeddings are still built lazily on the first question, and that cost counts toward 本篇摘要 — so the embedding usage is recorded before the summary total is read
- Posts quoted replies with @mentions
- `handle_private_message()`: the DM path (admin health check); `on_message` routes `type == 'private'` here before the stream logic

**health.py**: admin health check over Zulip DM
- `is_authorized_dm()`: only ONE-TO-ONE DMs (`display_recipient` has exactly 2 people) from an email in `ADMIN_EMAILS`. Group DMs are refused even from an admin, because the report would leak to the other members. Non-admins get no reply at all — only an info log with the email the bot saw (Zulip may show bots fake emails when email visibility is restricted)
- `build_status_report()`: HF page reachability, OpenAI key validity via the free models-list endpoint (never a paid call), disk free for the filesystem holding `paper_pdf/` (NOT `.` — in Docker `.` is `/app` in the container layer), uptime / last successful cycle / paper counts, configured models. Network checks use a 10s timeout — the OpenAI client is built with `max_retries=0` (the SDK default of 2 retries would hold the Zulip listener thread 30s+), and the HF `requests` timeout applies per socket operation. The report runs inline on the listener thread, so stream Q&A waits while it is built. Every check is isolated: one failing check marks only that line ❌
- Uptime and last-cycle time live in process memory (`STARTED_AT`, `mark_cycle_done()` called by `read_daily_papers.py` only when `update_paper()` returns `True` — it returns `False` when fetching/parsing the HF list fails, so a stalled pipeline shows a stale 上一輪更新 instead of a fresh one). Only `read_daily_papers.py` starts the Zulip listener, so the DM health check does not exist in `read_paper.py` runs
- Must NOT import `gpt4o_technical_analyst` (its import-time env checks and client setup)

**pricing.py**: OpenAI price table (USD / 1M tokens) and the `Usage` dataclass. Prices are hard-coded and MUST be updated by hand when OpenAI changes them; unknown models yield `cost_usd = None`, never 0

**formatting.py** / **logging_config.py**: shared Markdown formatting and logger setup used by both entry points. `json_to_md()` link line order: `[huggingface]`, `[pdf]`, `[project page]`, `[github]`; empty links are omitted. `format_cost_footer()` builds the Q&A cost footer

### Configuration

**Environment variables** (in `.env`, see `.env.example`):
- `OPENAI_API_KEY`: Required for gpt-6-luna and embeddings
- `OPENAI_ORG_ID`: OpenAI organization ID
- `MIN_SLEEP_SECONDS` / `MAX_SLEEP_SECONDS`: polling interval bounds
- `ZULIP_INSECURE_SSL`: set to `true` only for self-signed certs in dev
- `ADMIN_EMAILS`: comma-separated admins allowed to get the health report via one-to-one DM; empty disables it

**Zulip credentials**: `.zuliprc` (see `.zuliprc.example`). This file is gitignored and MUST NOT be committed.

### Directory Structure
- `huggingface_dailypaper/`: Cached HTML and JSON from Hugging Face (dated with content hash)
- `paper_pdf/`: Downloaded PDFs (named by arXiv ID like `2407.19672.pdf`)
- `embedding_db/`: FAISS vector stores per paper (`{paper_id}.db/`)
- `md/`: Generated markdown summaries (named by paper ID)
- `log/`: Application logs (`daily_papers.log` / `read_paper.log` with daily rotation, `error.log` for failures)
- `tests/`: pytest suite (offline only — no network or OpenAI calls)
- `papers.db`: SQLite database

### Testing
```bash
pytest tests/ -q
```
Tests cover the retry state machine, HTML/API parsing (including the API-unavailable fallback),
Markdown formatting, topic normalization, and token/cost tracking. They never hit the network or OpenAI:
LLMs are replaced with `GenericFakeChatModel`, and tiktoken encodings are monkeypatched (they download on first use).

### Error Handling
- PDF download failures are logged to `log/error.log` with timestamps
- Failed PDFs are deleted from disk to allow retry (see `_remove_broken_pdf()` in read_paper.py)
- Failures are recorded in the database with `status='failed'` and an incremented `retry_count`;
  after `MAX_RETRY` (3) attempts the paper is skipped permanently. Without this, a broken PDF
  would be re-downloaded and re-sent to the API on every single cycle

### Important Implementation Details

**Duplicate prevention**: `should_skip_paper(get_paper(conn, paper_id), paper_id, MAX_RETRY)` — checks
both completion status and retry count, not merely existence

**Content hashing**: Hugging Face HTML is hashed (SHA256) and used in the cache filename

**LangChain prompt engineering**: The summarization prompt in `sumarize_paper()` defines the specific academic tone and structure. Key requirements:
- Taiwan usage (台灣用語)
- Academic but slightly witty/sarcastic tone
- Structured output with 6 fields, with explicit length limits (主題 3–5 keywords; 摘要 exactly 5 points ≤35 chars each; 分析 ≤150 chars; 結論 ≤100 chars). gpt-6-luna writes ~3x longer without them, which forces readers to click 顯示更多 in Zulip; the limits match the old gpt-4o-mini output
- Focus on purpose, methods, contributions, contradictions, future directions

**Zulip bot interaction**: Bot only responds to messages that quote it. Uses regex to extract the new question from the quoted content, and only that extracted question is passed to `answer_question()` — passing the whole message would feed the bot's own previous summary back into the retrieval

**Random sleep intervals**: To avoid rate limiting, `read_daily_papers.py` sleeps 30-60 minutes between checks

## Notes for Development

- All user-facing text is in Traditional Chinese with Taiwan terminology
- The summarization prompt emphasizes critical analysis (purpose, methods, improvements, contradictions, future work)
- PDF downloads use ArXiv IDs extracted from Hugging Face links
- FAISS embeddings enable semantic search for Q&A without reprocessing papers
- The system is designed to run continuously with graceful handling of failures
