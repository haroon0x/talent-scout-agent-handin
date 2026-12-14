# Talent Market Scout — one-page write-up

**What it is.** A LangGraph agent that turns a hiring request into a
talent-market brief: demand, pay, skills and hiring outlook, with every number
traceable to real postings. A web UI (assistant-ui + FastAPI) and a small
`talent-scout` CLI sit on the same session layer, so both show the same run.

## Architecture

`intake → assess_clarity → (clarify?) → plan → fetch → (broaden → fetch)* →
analyze → research → brief → done`

- **assess_clarity** asks the model for a structured verdict and at most three
  questions. The conditional edge skips `clarify` when the request is specific.
- **clarify** calls `interrupt()` once. The same checkpointed thread resumes
  with `Command(resume=answers)`; no second pause was added.
- **plan** and **broaden** return structured `SearchPlan` and `BroadenRequest`
  objects. The fetch→broaden edge is taken while relevant postings are under
  the target (30 by default, configurable), at most twice.
- **fetch** binds `search_jobs`, `web_search` and `read_page` to the model and
  runs a tool-calling loop. The cap is a loop guard, not a query plan; the model
  chooses the calls. Web pages become postings only after `read_page` and a
  separate structured extraction, so snippets cannot count as evidence.
- **analyze** runs deterministic Python: dedupe, relevance, salary
  annualization and median/p25/p75, skill tallies, employer counts. The model
  extracts per-posting skills and structured web postings; Python keeps only
  skills that appear in the posting text.
- **research** reads a couple of external sources for context. It never feeds
  the posting counts or salary stats.
- **brief** has the model write the summary, insights, confidence tags,
  recommendations, outlook and assumptions. Python validates evidence bounds
  and cited research URLs, retries once on an invalid draft, then falls back to
  a facts-only brief. Python renders the Markdown and the run notes; it never
  assigns confidence.

Runs are checkpointed with LangGraph (`SqliteSaver` for the CLI, `MemorySaver`
in the web server). A paused CLI run can resume in a new process; a web run
resumes while the server process is alive.

## Human-in-the-loop

The pause is the only blocking interaction. The web UI is a dark, minimal
chat: the assistant asks its questions one at a time in the thread, the user
answers in the composer, and the same run resumes. The CLI either prompts on a
TTY, takes `--answers`, or prints the thread id, the questions and an exact
`talent-scout resume …` command, exiting 2 so a script can distinguish a pause
from a failure. Blank answers become "Not sure"; the brief records the
questions and answers in its run notes.

## Failure modes handled

- **A source fails or a key is missing:** other sources still run; per-source
  reports and assumptions reach the brief. Adzuna being absent is stated
  explicitly because Himalayas and Jobicy are remote-only.
- **Thin results:** the model broadens the titles and date range up to twice,
  then the brief says the sample is directional instead of padding it.
- **Malformed model output:** clarity and planning have deterministic
  fallbacks; the brief gets one validation retry and then a facts-only draft.
- **Zero postings:** salary is reported as not disclosed and nothing is
  invented; confidence is left to the model.
- **No FX:** salary stays in the market currency; mismatched currencies are
  excluded and disclosed. Missing pay periods are treated as annual and noted.
- **Tool loops and crashes:** the tool cap stops runaway calls; a failed run is
  a readable `failed` result with a clean error, never a traceback.
- **A stalled model call:** every request has a finite timeout and one retry,
  so a dead connection is abandoned instead of hanging the whole run.

## Deliberate limits and what is next

The relevance gate is a shared-token title match, so an adjacent title such as
"Cyber Watch Analyst" can pass a "Data Analyst" search; a small classifier or
embeddings would tighten precision. Ember reasons until its output budget is
gone by default, which made early runs slow and left no room for the answer;
the OpenCode Go API exposes a reasoning-effort knob, so the agent sets it to
`low` and puts a timeout and one retry around each call. A stalled request now
fails and retries on a fresh connection instead of hanging the run. Web
research and Adzuna were unconfigured for the sample runs, so those notes say
the coverage is remote-only. There is no deployed link, no second pause for
search-plan approval, and no long-term preference store; those are the natural
next additions, along with an MCP adapter over the same `Runner` and parallel
batch analysis.

The two runs in `samples/` are a clear request that goes straight through and
an ambiguous one that pauses, with the questions asked preserved in both JSON
and Markdown. The README has setup, CLI/UI usage and the configuration surface.
