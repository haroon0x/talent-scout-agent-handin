# Demo walkthrough script (2–3 minutes)

Before recording:

- `.env` has a working LLM key (OpenCode Go or OpenRouter).
- `uv run talent-scout serve --no-open` is running; open
  <http://127.0.0.1:8000>.
- Adzuna and a search-provider key are optional. Without them the run notes
  say that on-site coverage is missing and research was skipped; that is part
  of the demo, not a failure.
- The free Ember model is quick with the default `LLM_REASONING_EFFORT=low`,
  but do not wait on a live search on camera if the network is slow: the clear
  sample in `samples/` is a completed run you can show instead.

## 0:00–0:20 — What it is

Show the dark chat and its history sidebar.

> This is Talent Market Scout. It takes a role, a market and any other
> requirements, reads real job postings, and writes a market brief for a
> recruiter or client: demand, pay, skills and hiring outlook. It reads
> postings, never candidates.

## 0:20–0:50 — Start a clear run

Type **Data Analyst in Austin, Texas** and send. Point at the run card and the
timeline: request, clarity check, search plan, postings, analysis, research,
brief.

> The model decides which tools to call and writes the brief. Python fetches,
> dedupes, computes the salary statistics and skill tallies, and validates the
> draft, so every number traces back to the postings.

## 0:50–1:20 — The pause

Start **Software Engineer in United States**. The model pauses and asks its
questions in the chat, one at a time. Answer **Backend** and **Nationwide,
remote is fine** in the composer. The same checkpointed thread resumes.

> This is the only blocking interaction: a LangGraph `interrupt()` that
> resumes with `Command(resume=...)` on the same thread. The CLI prints an
> exact resume command and exits 2, so a script can tell a pause from a
> failure.

## 1:20–1:55 — The brief

Show the brief in the thread: summary, insight cards with High/Medium/Low tags
and posting counts, the salary band, top skills, the outlook and the run notes.
Open the sidebar and reopen the earlier chat to show the history.

> The model owns the insights and the confidence tags. Python computes the
> median and the middle 50%, counts skills once per posting, and sends the
> draft back once if it cites numbers that are not in the fact sheet.

## 1:55–2:20 — Honesty about coverage

Open **Run notes**. Point at the Adzuna-missing note, the research-skipped
note and the salary-disclosure caveat.

> It says what it does not know. Without Adzuna the keyless sources are
> remote-only; without a search key it skips research rather than inventing
> context.

## 2:20–2:40 — Architecture and next

> The graph is intake → clarity → plan → fetch/broaden → analyze → research →
> brief. The CLI and the web UI share one runner and one result type. Next
> steps are a stricter relevance gate, a deployed link, and an MCP adapter
> over the same runner.
