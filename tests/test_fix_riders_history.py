"""Tests for the stopgap GC reconstruction in scripts/fix_riders_history.py."""

import importlib.util
from pathlib import Path

import pandas as pd
import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "fix_riders_history.py"
spec = importlib.util.spec_from_file_location("fix_riders_history", SCRIPT)
assert spec is not None and spec.loader is not None
fix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fix)


def write_edition(
    data_dir: Path, stages: list[float], ranked_stages: list[float]
) -> Path:
    """A 2027 edition whose GC is missing; returns the riders history file."""
    riders = data_dir / "TDF_Riders_History.csv"
    pd.DataFrame(
        {"Year": [2026], "Rank": [1], "Rider": ["OLD"], "TotalSeconds": [1]}
    ).to_csv(riders, index=False)
    pd.DataFrame({"Year": 2027, "Stages": stages, "TotalTDFDistance": 3300}).to_csv(
        data_dir / "TDF_Stages_History.csv", index=False
    )
    rows = [
        {
            "Year": 2027,
            "Stages": stage,
            "Ranking type": "Individual (Stage)",
            "Rider": rider,
            "Team": "TEAM",
            "TotalSeconds": 3600 + offset,
        }
        for stage in ranked_stages
        for rider, offset in (("A", 0), ("B", 10))
    ]
    pd.DataFrame(rows).to_csv(data_dir / "TDF_All_Rankings_History.csv.gz", index=False)
    return riders


def test_rebuilds_gc_when_every_stage_is_ranked(tmp_path: Path) -> None:
    riders = write_edition(tmp_path, [1, 2, 3], [1, 2, 3])
    assert fix.fix_riders_history_file(tmp_path, "TDF")
    gc = pd.read_csv(riders)
    gc = gc[gc["Year"] == 2027]
    assert gc["Rider"].tolist() == ["A", "B"]
    assert gc["TotalSeconds"].tolist() == [3 * 3600, 3 * 3600 + 30]


@pytest.mark.parametrize("stages", [[1, 2, 3], []])
def test_refuses_when_a_stage_is_unranked(
    tmp_path: Path, stages: list[float], capsys: pytest.CaptureFixture[str]
) -> None:
    # Stage 2 is a team time trial without an individual ranking
    riders = write_edition(tmp_path, stages, [1, 3])
    before = riders.read_text()
    assert not fix.fix_riders_history_file(tmp_path, "TDF")
    assert riders.read_text() == before
    assert "Not reconstructing" in capsys.readouterr().out
