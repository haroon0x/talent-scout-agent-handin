"""Render the structured brief as readable Markdown.

The model writes the brief JSON; this module only formats it for people. It
does not add findings, numbers or confidence tags.
"""

from talent_scout_agent.models import Brief


def render_brief_markdown(
    brief: Brief | dict, *, role: str = "", location: str = ""
) -> str:
    data = Brief(**brief) if isinstance(brief, dict) else brief
    lines: list[str] = []
    heading = " — ".join(part for part in (role, location) if part)
    if heading:
        lines.append(f"# Talent market brief: {heading}\n")

    lines.append("## Summary\n")
    lines.append(data.summary.strip() + "\n")

    lines.append("## Insights\n")
    if data.insights:
        for insight in data.insights:
            lines.append(
                f"- **{insight.confidence}** · {insight.evidence_count} posting"
                f"{'' if insight.evidence_count == 1 else 's'} — "
                f"{insight.text.strip()}"
            )
    else:
        lines.append("_No model-written insights; see the run notes._")
    lines.append("")

    lines.append("## Recommendations\n")
    lines.append(f"- **Suggested title:** {data.recommendations.suggested_title}")
    lines.append(f"- **Salary band:** {data.recommendations.salary_band}")
    if data.recommendations.top_skills:
        lines.append(
            "- **Skills to lead with:** "
            + ", ".join(data.recommendations.top_skills)
        )
    else:
        lines.append("- **Skills to lead with:** not enough evidence to rank skills")
    lines.append("")

    lines.append("## Hiring outlook\n")
    lines.append(f"**{data.hiring_outlook}** — {data.outlook_reason.strip()}\n")

    if data.market_context:
        lines.append("## Market context\n")
        lines.append(
            "_External context from the research sources. It is not evidence "
            "from the postings and is not counted in the brief's statistics._\n"
        )
        for item in data.market_context:
            sources = ", ".join(item.sources)
            suffix = f" ({sources})" if sources else ""
            lines.append(f"- {item.text.strip()}{suffix}")
        lines.append("")

    notes = data.run_notes
    lines.append("## Run notes\n")
    lines.append(
        "- **Questions asked:** "
        + ("; ".join(notes.questions_asked) if notes.questions_asked else "none")
    )
    if notes.answers_given:
        lines.append("- **Answers given:** " + "; ".join(notes.answers_given))
    lines.append(f"- **Postings analysed:** {notes.postings_analysed}")
    lines.append(f"- **Broaden retries:** {notes.retries}")
    if notes.assumptions:
        lines.append("- **Assumptions:**")
        lines.extend(f"  - {item}" for item in notes.assumptions)
    return "\n".join(lines).rstrip() + "\n"
