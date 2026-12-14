import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "spikes"))

from graph_spike import run_spike  # noqa: E402


def test_clear_skips_pause_and_ambiguous_resumes():
    result = run_spike()
    assert "Bangalore" in result["clear_verdict"]
    assert len(result["questions_asked"]) == 2
    assert "Austin only" in result["resumed_verdict"]
