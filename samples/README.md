# Sample runs

Two real runs produced by the agent through the CLI with the free Ember model
(OpenCode Go, reasoning effort `low`) on 13 December 2026. Both used the
default target of 30 relevant postings. Adzuna and the web-research providers
were not configured, so the keyless sources (Himalayas, Jobicy) supplied the
postings and the run notes say that research was skipped.

## Clear request — Data Analyst, Austin, Texas

- No clarifying pause; the run completed in one pass.
- 48 relevant postings from 34 employers; 40 postings disclosed salary.
- Median USD 134,000 per year; middle 50% USD 90,000–155,611.
- Files: `clear-data-analyst-austin.run.json` (the full result, including
  events, source reports and run notes), `clear-data-analyst-austin.json`
  (brief JSON) and `clear-data-analyst-austin.md` (the readable brief).
- Known limitation visible here: the title-token relevance gate lets adjacent
  security-analyst titles into a Data Analyst search, so the skill list is
  skewed toward incident response and security monitoring. A stricter
  relevance rule is listed as future work in `WRITEUP.md`.
- Adzuna was unconfigured, so on-site Austin coverage is missing; the keyless
  sources are remote-only. The run notes state this.

## Ambiguous request — Software Engineer, United States

- The model paused with two questions:
  1. Which software engineering discipline are you hiring for (e.g., frontend,
     backend, full-stack, mobile)?
  2. Which city or state in the United States should we search, or is
     nationwide/remote US acceptable?
- Answers: `Backend`; `Nationwide, remote is fine`.
- 47 relevant postings from 34 employers; 31 postings disclosed salary.
- Median USD 203,500 per year; middle 50% USD 160,250–236,000.
- Files: `ambiguous-software-engineer-us.pause.json` (the exact paused state,
  with the questions still pending), `ambiguous-software-engineer-us.run.json`
  (the final result; `questions_asked` and `answers` are inside),
  `ambiguous-software-engineer-us.json` and `ambiguous-software-engineer-us.md`
  (the brief).
- The questions asked and the answers given also appear in the Markdown's
  **Run notes** section.

## Reproducing

```bash
uv run talent-scout run --role "Data Analyst" --location "Austin, Texas" \
  --thread-id clear-data-analyst-austin --out samples
```

The numbers move as the live job feeds change. Setup, keys and the full
configuration surface are in the root [README](../README.md) and
[.env.example](../.env.example).
