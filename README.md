# Talent Market Scout

A human-in-the-loop LangGraph agent that turns a hiring request into an
evidence-backed talent-market brief for a role and location. It reads **job
postings**, not candidates: how many ads are open, how recent they are, which
employers are hiring, what they pay, and which skills they ask for.

The model decides whether the request needs a clarifying question, plans the
search, chooses the tools, and writes the brief and its confidence tags.
Python fetches, dedupes, computes every statistic, validates the draft and
renders the Markdown. A run pauses only when the model says the request is
ambiguous; the same checkpointed thread resumes with the answers.

## Output

A completed run produces:

- a **summary** of the market for the role and location;
- 3 to 6 **insights**, each with the model's confidence tag and the number of
  postings behind it;
- **recommendations** for the job ad: suggested title, salary band and the top
  skills to lead with;
- a **hiring outlook** (`Favourable`, `Competitive` or `Hard to fill`) and the
  reason for it;
- optional **market context** from external research, with cited URLs and a
  clear note that it is not posting evidence;
- **run notes**: questions asked, answers given, postings analysed, retries and
  data assumptions.

Salary is reported in the market's own currency. There is no FX conversion.

## Architecture

```text
intake -> assess_clarity -> (clarify?) -> plan -> fetch -> (broaden -> fetch)*
       -> analyze -> research -> brief -> done
```

| Step | Owner | What happens |
| --- | --- | --- |
| `intake` | Python | Normalizes the request and starts a clean state. |
| `assess_clarity` | Model | Structured verdict: does the request need clarification? |
| `clarify` | Human pause | One `interrupt()` with at most three questions. |
| `plan` | Model | 2–4 title variants, location and date range. |
| `fetch` | Model + tools | The model calls `search_jobs`, and optionally `web_search` / `read_page`. The tool-call cap is a loop guard. |
| `broaden` | Model | Proposed at most twice when relevant postings are under the target. |
| `analyze` | Python | Dedupe, relevance, salary annualization and quartiles, employer counts, skill tallies. |
| `research` | Model + tools | Reads a few external pages for context; never counts them as postings. |
| `brief` | Model, validated by Python | The model writes the narrative, insights, confidence and outlook; Python checks evidence bounds and numbers, retries once, then falls back to a facts-only brief. |

The two conditional edges are exactly the two decisions: `clear?` after
`assess_clarity` and `enough?` after `fetch`. Everything runs on one LangGraph
thread, checkpointed with `SqliteSaver` in the CLI and `MemorySaver` in the web
server. A paused thread can be resumed in a new process from the CLI.

A visual map of the request flow, the ownership split and the data contract
is in [docs/architecture.html](docs/architecture.html). The captioned demo
walkthrough (2:38) is in [docs/demo.mp4](docs/demo.mp4).

## Human-in-the-loop

The pause is the only blocking interaction:

1. The run returns `awaiting_answers` with the model's questions.
2. The web UI asks them in the chat, one at a time, and submits your replies;
   the CLI prompts on a TTY, takes `--answers`, or prints an exact resume
   command and exits with status 2.
3. The answers go back into the same thread with `Command(resume=...)`.
4. Blank or vague answers are accepted; if every answer is vague, the run
   records that assumption and searches with the original request.

## Setup

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env
# edit .env: set the LLM provider key and any source keys you have
```

`.env.example` selects OpenCode Go (`LLM_PROVIDER=opencode_go`, model
`muse-ember-1.1-free`); with the variable unset the code defaults to
OpenRouter (`meta/muse-ember-1.1:free`). Set the provider to whichever key you
have and fill that key in. Free models only: there is no paid fallback in the
code. On OpenCode Go the reasoning effort defaults to `low`; Ember otherwise
spends its whole output budget reasoning and has nothing left for the answer.

Adzuna needs `ADZUNA_APP_ID` and `ADZUNA_API_KEY`; without them the two
keyless sources (Himalayas and Jobicy) still work but they are remote-only, so
city/on-site coverage is thin. Web research additionally needs one of
`TINYFISH_API_KEY`, `EXA_API_KEY` or `PARALLEL_API_KEY`; Jina Reader works
without a key at a lower rate limit. The agent runs without any research key
and records that research was skipped.

## CLI

```bash
# Start a run. --out writes the full run, the brief JSON and the Markdown.
uv run talent-scout run \
  --role "Data Analyst" --location "Austin, Texas" \
  --out runs

# If it paused: answer the questions and finish the same thread.
uv run talent-scout resume <thread-id> \
  --answers '{"Which city?": "Austin", "Which discipline?": "Product analytics"}' \
  --out runs

# Read a saved thread back.
uv run talent-scout show <thread-id> --markdown

# Start the web UI (FastAPI + the built frontend).
uv run talent-scout serve
```

Useful flags: `--min-postings N` (default 30), `--max-tool-calls N` (default
8), `--state-db PATH`, `--json`, `--markdown`, `--details TEXT`, `--no-color`.
Exit codes: `0` completed, `2` awaiting answers, `1` failed.

## Web UI

```bash
uv run talent-scout serve            # http://127.0.0.1:8000
uv run talent-scout serve --port 9000 --no-open
```

The browser UI is React + TypeScript with `@assistant-ui/react`, served by
FastAPI from the prebuilt assets in `src/talent_scout_agent/webui/`. It is a
very dark, minimal chat. You describe the role, the market and any other
requirements in one message. The assistant asks clarifying questions in the
same chat, one at a time, and continues the run with your answers. The brief
appears in the thread with insight cards, recommendations, the outlook,
downloads (JSON/Markdown) and the run notes. A sidebar lists the runs from the
current server process so you can reopen an earlier chat.

Frontend source lives in `frontend/`. Rebuild after editing it:

```bash
cd frontend
bun install
bun run build        # typechecks, then writes the built assets into src/
```

The HTTP surface is small:

- `POST /api/runs` — start a run
- `GET /api/runs` — the runs this server process has kept, newest first
- `GET /api/runs/{thread_id}` — the current result, including questions/events
- `POST /api/runs/{thread_id}/answers` — resume a paused run
- `GET /api/runs/{thread_id}/brief.json` / `brief.md` — downloads
- `GET /api/health` — provider/model/search readiness, never a secret

## Configuration

All settings live in `.env` (gitignored). See `.env.example` for the full set.

| Variable | Purpose | Default |
| --- | --- | --- |
| `LLM_PROVIDER` | `openrouter` or `opencode_go` | `openrouter` |
| `OPENROUTER_API_KEY` / `OPENCODE_API_KEY` | provider credentials | required for the chosen provider |
| `LLM_MODEL` / `LLM_BASE_URL` / `LLM_API_KEY` | optional overrides | provider defaults |
| `LLM_MAX_TOKENS` | output token budget | `8192` |
| `LLM_TIMEOUT` / `LLM_MAX_RETRIES` | per-request timeout and retries | `120` / `1` |
| `LLM_REASONING_EFFORT` | Ember reasoning effort on OpenCode Go | `low` |
| `ADZUNA_APP_ID` / `ADZUNA_API_KEY` | city/on-site source | unset |
| `EXA_API_KEY` / `PARALLEL_API_KEY` / `TINYFISH_API_KEY` | web search | unset |
| `JINA_API_KEY` | page reader | unset (keyless lower limits) |
| `WEB_SEARCH_PROVIDER` | `auto`, `tinyfish`, `exa`, `parallel` | `auto` |
| `WEB_READER` | `auto`, `jina`, `tinyfish`, `exa` | `auto` |
| `MIN_RELEVANT_POSTINGS` | relevant postings wanted before analysis | `30` |
| `TOOL_CALL_CAP` | search/read calls per fetch round | `8` |
| `TALENT_SCOUT_STATE_DB` | CLI checkpoint file | `.talent-scout/checkpoints.sqlite` |

## Sources and research

- **Adzuna** — searches by city and returns on-site roles; needs a free key.
- **Himalayas**, **Jobicy** — keyless job APIs, remote-only.
- **TinyFish**, **Exa**, **Parallel** — web search during fetch (to find ads)
  and research (for context). Search snippets are never evidence: a page must
  be read and parsed before an ad can count.
- **Jina Reader** — turns a page into clean Markdown for `read_page`.

Every posting or source failure is reported in the run notes; one failing
source never stops the others.

## Samples

`samples/` holds two real runs produced with the CLI:

| Run | Request | What it shows |
| --- | --- | --- |
| clear | Data Analyst, Austin, Texas | completes without a pause |
| ambiguous | Software Engineer, United States | pauses with questions; the answers and final brief are kept |

For each run the directory contains the final run document (`.run.json`), the
structured brief (`.json`), the readable brief (`.md`), and for the paused run
the state at the pause (`.pause.json`). The pause file keeps the intake,
clarity and interrupt events; the final run JSON keeps `questions_asked` and
`answers`, and the brief's run notes repeat them. `samples/README.md` records the exact
requests, answers and the environment they were produced in.
`docs/DEMO.md` has a 2–3 minute walkthrough script for the demo.

## Tests

```bash
uv run pytest
```

The suite uses fake models and mocked HTTP: no network, no API key and no
browser needed. It covers the graph flow, interrupt/resume, the CLI, the HTTP
API, the built UI's assets, source normalization and failure paths, research
tools, salary/relevance rules and the brief validation.

## Project layout

```text
src/talent_scout_agent/
  graph.py       LangGraph nodes, routing and the model/Python split
  runner.py      shared start/pause/resume session layer and RunResult
  server.py      FastAPI API and static UI host
  cli.py         talent-scout run/resume/show/serve
  analysis.py    deterministic salary, employer and skill statistics
  sources.py     Adzuna / Himalayas / Jobicy clients, normalization, dedupe
  web.py         search and page-reader providers, URL safety
  tools/         model-facing LangChain tools
  prompts.py     one prompt per model call
  models.py      Pydantic schemas
  render.py      brief JSON -> Markdown
  config.py      .env settings
  webui/         built frontend assets
frontend/        React + TypeScript source (assistant-ui)
tests/           pytest suite
samples/         two sample runs, JSON and Markdown
author/DECISIONS.md  architecture decision log
WRITEUP.md       one-page write-up
```

## Deliberate limits

- The relevance gate is a shared-token title match, so an adjacent title such
  as "Cyber Watch Analyst" can pass a "Data Analyst" search. A classifier or
  embeddings would tighten precision.
- The free Ember model is reasoning-heavy and slow; the tool cap bounds work
  rather than wall time. A request that stalls is abandoned after
  `LLM_TIMEOUT` and retried once on a fresh connection.
- There is no second pause for approving a search plan, no deployed public
  URL, and no long-term preference store. An MCP adapter over the same
  `Runner` is the natural next surface.
