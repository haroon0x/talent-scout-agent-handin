# Decisions

Only architecture and design decisions go here. Not minute or irrelevant decisions.
Incremental only: add entries as the architect states them, do not populate in bulk.

## Roles

- Haroon: architect, design, and all decisions.
- Assistant: execution and writing code.
- Graph design: Haroon designs the graph (nodes, edges, state, routing). Assistant wires and implements that design in code.

## Providers and APIs

- LLM: OpenCode Go (active in `.env` and the samples) and OpenRouter (alternate), same model. Go: `muse-ember-1.1-free`; OpenRouter: `meta/muse-ember-1.1:free`. Provider selected by `LLM_PROVIDER`.
- Free model only: the free Ember model, no paid model and no paid fallback.
- Jobs and search pool: Adzuna plus other job APIs and search APIs (Parallel, Exa, TinyFish, others), including Himalayas and Jobicy as sources to use as well, so the agent can draw from a wide pool.

## Graph and analysis

- Tool calling: the model decides which tools to call. A hard cap on tool calls per fetch round is a loop guard, not a limit on the model's choices.
- Clarification: the model judges whether the request is clear; the graph pauses only when it says no.
- Numbers: Python computes counts, salary stats and skill tallies. The model extracts per-posting details and writes the brief JSON.
- Insights: the model writes the insights and assigns each confidence band. Python does not assign or override them.
- Node granularity: balanced; one node per brief step, with the two routing decisions on conditional edges.
- Salary: reported in the market's currency for now; no FX conversion.
- Enough postings: 30 relevant by default, configurable upward, starting small.

## Interface

- Web UI: assistant-ui (React/TypeScript) on a FastAPI backend. It is the primary interface and owns the clarification pause.
- Chat-first intake: the user states the role, the market and any other requirements in one message. The agent asks for missing details in the chat, like a normal assistant.
- UI look: very dark, minimal, ChatGPT-like.
- Clarification is conversational: the agent asks its questions as chat messages and the user answers in the composer, not in a form or card.
- CLI: yes, thin (`run`, `resume`, `show`, `serve`). Not a TUI. It is for sample runs, scripted use and a live fallback.
- Both surfaces use the same `Runner` and `RunResult`; neither surface holds its own agent logic.
- MCP: a remote MCP adapter over the same `Runner` is optional later scope, not built in this iteration.

## Research

- The agent may search the web (TinyFish, Exa or Parallel) and read pages with Jina Reader to add current external context to the brief.
- Real job ads found through web search and read count as postings and evidence. A page only becomes a posting after it is read and extracted; a snippet never counts.
- Research articles, salary reports and other non-ad pages are context only. They never supply posting counts, salary statistics or skill tallies.
- Web research is skipped cleanly when no search provider key is configured, and the run notes say so.

## Tooling

- Python tooling: uv (`uv sync`, `uv run`).

## Build order

- Backend properly built first.
- Interface is UI, CLI, and backend stuff, in that build order: backend first.
