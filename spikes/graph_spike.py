"""Minimal LangGraph spike: conditional edge + interrupt/resume + checkpointer.

No LLM, no network. Proves the plumbing the real graph will use:
a clear request goes straight through, an ambiguous one pauses with
questions and resumes on the same thread_id via Command(resume=...).

Run: uv run python spikes/graph_spike.py
"""

import json
from typing import TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt


class SpikeState(TypedDict, total=False):
    role: str
    location: str
    needs_clarification: bool
    clarifying_questions: list[str]
    clarifying_answers: dict[str, str]
    verdict: str


def intake(state: SpikeState) -> dict:
    ambiguous = state["role"].strip().lower() == "engineer" and (
        state["location"].strip().lower() == "texas"
    )
    if ambiguous:
        return {
            "needs_clarification": True,
            "clarifying_questions": [
                "Which engineering field: software, civil, mechanical, other?",
                "Texas statewide, or one city?",
            ],
        }
    return {"needs_clarification": False, "clarifying_questions": []}


def route_after_intake(state: SpikeState) -> str:
    return "clarify" if state.get("needs_clarification") else "done"


def clarify(state: SpikeState) -> dict:
    answers = interrupt({"questions": state.get("clarifying_questions", [])})
    return {"clarifying_answers": dict(answers or {}), "needs_clarification": False}


def done(state: SpikeState) -> dict:
    answers = state.get("clarifying_answers") or {}
    detail = f" answers={answers}" if answers else " (no pause)"
    return {"verdict": f"{state['role']} in {state['location']}{detail}"}


def build_spike_graph():
    graph = StateGraph(SpikeState)
    graph.add_node("intake", intake)
    graph.add_node("clarify", clarify)
    graph.add_node("done", done)
    graph.add_edge(START, "intake")
    graph.add_conditional_edges("intake", route_after_intake, ["clarify", "done"])
    graph.add_edge("clarify", "done")
    graph.add_edge("done", END)
    return graph.compile(checkpointer=MemorySaver())


def run_spike() -> dict:
    app = build_spike_graph()

    clear = app.invoke(
        {"role": "Data Analyst", "location": "Bangalore"},
        {"configurable": {"thread_id": "spike-clear"}},
    )
    assert "__interrupt__" not in clear, "clear request must not pause"

    paused = app.invoke(
        {"role": "Engineer", "location": "Texas"},
        {"configurable": {"thread_id": "spike-ambiguous"}},
    )
    assert "__interrupt__" in paused, "ambiguous request must pause"
    questions = paused["__interrupt__"][0].value["questions"]

    resumed = app.invoke(
        Command(resume={"field": "Software", "scope": "Austin only"}),
        {"configurable": {"thread_id": "spike-ambiguous"}},
    )
    assert "Austin only" in resumed["verdict"], "resume must land on same thread"

    return {
        "clear_verdict": clear["verdict"],
        "questions_asked": questions,
        "resumed_verdict": resumed["verdict"],
    }


if __name__ == "__main__":
    result = run_spike()
    print(json.dumps(result, indent=2))
    print("SPIKE PASS: clear skips pause, ambiguous interrupts and resumes on same thread")
