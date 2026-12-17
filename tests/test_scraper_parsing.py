"""Unit tests for the scraper's pure parsing logic (no network access)."""

import asyncio
from types import SimpleNamespace
from typing import Callable

import pandas as pd
import pytest
from bs4 import BeautifulSoup

from letourdataset.scraper import Scraper, parse_stage_number


def _as_all_rankings(rankings: "pd.DataFrame") -> "pd.DataFrame":
    """Add the columns _cleanup sorts the all-rankings frame by."""
    df = rankings.copy()
    df["Stages"] = 1
    df["Ranking type"] = "Individual (Stage)"
    return df


def make_scraper() -> Scraper:
    """Create a Scraper without running __init__ (which hits the network)."""
    return object.__new__(Scraper)


class TestGetSeconds:
    def test_full_time(self) -> None:
        assert Scraper._get_seconds("76h 00' 32''", "Total") == 273632

    def test_gap_with_plus(self) -> None:
        assert Scraper._get_seconds("+ 00h 04' 24''", "Gap") == 264

    def test_dash_means_zero(self) -> None:
        assert Scraper._get_seconds("-", "Gap") == 0

    def test_nan_means_zero(self) -> None:
        assert Scraper._get_seconds(float("nan"), "Gap") == 0

    def test_unparseable_means_zero(self) -> None:
        assert Scraper._get_seconds("not a time", "Total") == 0

    def test_large_gap_is_kept(self) -> None:
        # Early editions had gaps of several days: the last rider of 1903
        assert Scraper._get_seconds("+ 60h 57' 30''", "Gap") == 219450

    def test_implausible_total_is_kept(self) -> None:
        assert Scraper._get_seconds("51h 00' 00''", "Total") == 51 * 3600


class TestParseStageNumber:
    def test_regular_stage(self) -> None:
        assert parse_stage_number("Stage 1 : Paris > Lyon", 1903) == 1

    def test_split_stage(self) -> None:
        assert parse_stage_number("Stage 13.1 : A > B", 1934) == 13.1

    def test_prologue(self) -> None:
        assert parse_stage_number("Prologue : Nice > Nice", 1981) == 0

    def test_unparseable(self) -> None:
        assert parse_stage_number("garbage", 2000) is None


class TestYearPageParsing:
    """Parse a saved letourfemmes.fr 2025 year page."""

    @pytest.fixture
    def soup(self, load_fixture: Callable[[str], str]) -> BeautifulSoup:
        return BeautifulSoup(
            load_fixture("women_2025_year_page.html.gz"), "html.parser"
        )

    def test_get_stages(self, soup: BeautifulSoup) -> None:
        df = make_scraper()._get_stages(soup, 2025, 1169)
        assert list(df.columns) == [
            "Year",
            "TotalTDFDistance",
            "Stages",
            "Start",
            "End",
        ]
        assert len(df) == 9
        assert df["Stages"].tolist() == list(range(1, 10))
        assert df["Start"].iloc[0] == "Vannes"
        assert df["End"].iloc[0] == "Plumelec"

    def test_get_rankings(self, soup: BeautifulSoup) -> None:
        df = make_scraper()._get_rankings(soup)
        assert len(df) == 124
        assert df["Rider"].iloc[0] == "PAULINE FERRAND PREVOT"
        # Bib numbers are scraped separately and attached as 'Rider No.'
        assert df["Rider No."].notna().all()

    def test_year_and_distance_markup(self, soup: BeautifulSoup) -> None:
        year_tag = soup.find("h3")
        assert year_tag is not None
        assert int(year_tag.text[-4:]) == 2025


class TestParseRankingRows:
    def test_individual_stage_ranking(self, load_fixture: Callable[[str], str]) -> None:
        rows = Scraper._parse_ranking_rows(
            load_fixture("women_2025_stage5_individual.html.gz"),
            5,
            "Individual (Stage)",
            "ite",
        )
        assert len(rows) > 100
        first = rows[0]
        assert first["Rank"] == "1"
        assert first["Stages"] == 5
        assert first["Ranking type"] == "Individual (Stage)"
        assert "h" in first["Times"]

    def test_points_ranking_has_checkpoints(
        self, load_fixture: Callable[[str], str]
    ) -> None:
        """Regression test: the checkpoint used to be reset for every row,
        so the Checkpoint column was always None."""
        rows = Scraper._parse_ranking_rows(
            load_fixture("women_2025_stage5_points.html.gz"),
            5,
            "Points (Stage)",
            "ipe",
        )
        assert rows
        checkpoints = {row["Checkpoint"] for row in rows}
        assert checkpoints - {None}, "no checkpoint captured from the page"
        # Every row after the first checkpoint header carries a checkpoint
        assert all(row["Checkpoint"] is not None for row in rows)

    def test_empty_page_gives_no_rows(self) -> None:
        assert Scraper._parse_ranking_rows("<html></html>", 1, "x", "ite") == []

    def test_header_only_table_gives_no_rows(self) -> None:
        # As letour.fr serves 2022 stage 1, the Copenhagen time trial
        page = ranking_page(TIME_HEADER, [])
        assert Scraper._parse_ranking_rows(page, 1, "x", "ite") == []

    def test_placeholder_row_gives_no_rows(self) -> None:
        page = ranking_page(TIME_HEADER, [["No ranking"]])
        assert Scraper._parse_ranking_rows(page, 1, "x", "ite") == []

    def test_single_combativity_award_is_kept(
        self, load_fixture: Callable[[str], str]
    ) -> None:
        rows = Scraper._parse_ranking_rows(
            load_fixture("men_2019_stage3_combative.html.gz"),
            3,
            "Combative (Stage)",
            "ice",
        )
        assert [(row["Rank"], row["Rider"]) for row in rows] == [("1", "TIM WELLENS")]


class TestFinalGeneralClassificationFallback:
    """A just-finished edition has an empty GC table on its year page, so the
    GC is read off the general ranking after the final stage instead."""

    def test_year_page_gc_table_is_empty(
        self, load_fixture: Callable[[str], str]
    ) -> None:
        soup = BeautifulSoup(load_fixture("men_2026_year_page.html.gz"), "html.parser")
        assert make_scraper()._get_rankings(soup).empty

    def test_fallback_reads_the_official_gc(
        self,
        load_fixture: Callable[[str], str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        scraper = make_scraper()
        scraper._headers = {}
        requested: list[str] = []

        def fake_get(url: str, **kwargs: object) -> SimpleNamespace:
            requested.append(url)
            return SimpleNamespace(
                text=load_fixture("men_2026_final_general.html.gz"),
                raise_for_status=lambda: None,
            )

        monkeypatch.setattr("letourdataset.scraper.requests.get", fake_get)

        stages = pd.DataFrame({"Stages": [0, 1, 2, 21]})
        df = scraper._get_general_classification("http://x/ranking", stages, 2026)

        # The last stage is queried, as an integer and as the general ranking
        assert requested == ["http://x/ranking?stage=21&type=itg"]
        assert list(df.columns) == [
            "Rank",
            "Rider",
            "Rider No.",
            "Team",
            "Times",
            "Gap",
            "B",
            "P",
        ]
        assert len(df) == 158
        winner = df.iloc[0]
        assert winner["Rank"] == 1
        assert winner["Rider"] == "TADEJ POGACAR"
        assert winner["Times"] == "73h 56' 26''"
        # Bib numbers only exist on the ranking rows, not in the table cells
        assert winner["Rider No."] == 1

    def test_no_stages_gives_empty_frame(self) -> None:
        scraper = make_scraper()
        empty = pd.DataFrame({"Stages": pd.Series(dtype=float)})
        assert scraper._get_general_classification("http://x", empty, 2026).empty


class TestNonTimeEditionsHaveZeroedSeconds:
    """1907-1912 were decided on points and the source prints placeholder
    times (47h, 66h, 74h, ... for a race that actually took ~158h), so the
    derived seconds must stay 0 while the raw strings are kept."""

    def test_points_edition_seconds_are_zeroed(self) -> None:
        scraper = make_scraper()
        rankings = pd.DataFrame(
            {
                "Rank": [1, 2],
                "Rider": ["A", "B"],
                "Times": ["47h 00' 00''", "66h 00' 00''"],
                "Gap": ["-", "+ 19h 00' 00''"],
            }
        )
        stages = pd.DataFrame(
            {"Year": [1907], "Stages": [1], "Start": ["x"], "End": ["y"]}
        )
        out, _, _ = scraper._cleanup(
            stages, rankings, _as_all_rankings(rankings), 1907, 4488
        )
        assert (out["ResultType"] == "points").all()
        assert (out["TotalSeconds"] == 0).all()
        assert (out["GapSeconds"] == 0).all()
        # The scraped strings are left untouched
        assert out["Times"].tolist() == ["47h 00' 00''", "66h 00' 00''"]

    def test_time_edition_seconds_are_kept(self) -> None:
        scraper = make_scraper()
        rankings = pd.DataFrame(
            {
                "Rank": [1],
                "Rider": ["A"],
                "Times": ["73h 56' 26''"],
                "Gap": ["-"],
            }
        )
        stages = pd.DataFrame(
            {"Year": [2026], "Stages": [1], "Start": ["x"], "End": ["y"]}
        )
        out, _, _ = scraper._cleanup(
            stages, rankings, _as_all_rankings(rankings), 2026, 3333
        )
        assert out["ResultType"].iloc[0] == "time"
        assert out["TotalSeconds"].iloc[0] == 73 * 3600 + 56 * 60 + 26


def ranking_page(header: list[str], rows: list[list[str]]) -> str:
    """A minimal ranking page as letour.fr serves it."""
    head = "".join(f"<th>{cell}</th>" for cell in header)
    body = "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows
    )
    return (
        '<html><table class="rankingTable rtable js-extend-target">'
        f"<tr>{head}</tr>{body}</table></html>"
    )


TIME_HEADER = ["Rank", "Rider", "Team", "Times", "Gap", "B", "P"]
POINTS_HEADER = ["Rank", "Rider", "Team", "Points", "B"]
TEAM_HEADER = ["Rank", "Team", "Times", "Gap"]


def standings(*rows: tuple[str, str, str]) -> str:
    """An individual time table; each row is rank, rider and time."""
    return ranking_page(
        TIME_HEADER,
        [[rank, rider, "TEAM", time, "-", "", ""] for rank, rider, time in rows],
    )


class TestTableRows:
    def test_identical_pages_match(self) -> None:
        page = standings(("1", "A", "04h 00' 00''"), ("2", "B", "04h 00' 10''"))
        assert Scraper._table_rows(page) == Scraper._table_rows(page)
        assert Scraper._table_rows(page)[0] == ("1", "A", "TEAM", "04h 00' 00''")

    def test_stage_result_differs_from_standings(self) -> None:
        stage = standings(("1", "A", "04h 00' 00''"), ("2", "B", "04h 00' 10''"))
        overall = standings(("1", "B", "08h 00' 00''"), ("2", "A", "08h 00' 05''"))
        assert Scraper._table_rows(stage) != Scraper._table_rows(overall)

    def test_page_without_table_has_no_rows(self) -> None:
        assert Scraper._table_rows("<html></html>") == []


class TestStandingsServedAsStageRanking:
    """letour.fr serves the standings when a stage ranking is missing, as on
    the 2019 team time trial (stage 2): saved pages of both."""

    def test_individual_page_of_team_time_trial_is_the_standings(
        self, load_fixture: Callable[[str], str]
    ) -> None:
        standings_rows = Scraper._table_rows(
            load_fixture("men_2019_stage2_general.html.gz")
        )
        individual_rows = Scraper._table_rows(
            load_fixture("men_2019_stage2_individual.html.gz")
        )
        assert len(standings_rows) == 176
        assert individual_rows == standings_rows
        # Cumulative time after two stages, not a team time trial result
        assert standings_rows[0] == (
            "1",
            "MIKE TEUNISSEN",
            "TEAM JUMBO - VISMA",
            "04h 51' 34''",
        )


class TestGetAllRankings:
    """Ranking pages that show the overall standings are dropped."""

    @staticmethod
    def scrape(pages: dict[tuple[str, str], str], stages: list[float]) -> pd.DataFrame:
        scraper = make_scraper()
        scraper._aio_headers = {}
        requested: list[str] = []

        async def fake_fetch(session: object, url: str, semaphore: object) -> str:
            requested.append(url)
            query = dict(part.split("=") for part in url.split("?")[1].split("&"))
            return pages.get((query["stage"], query["type"]), "<html></html>")

        scraper._fetch = fake_fetch  # type: ignore[method-assign]
        df = asyncio.run(scraper._get_all_rankings("http://x/ranking", stages))
        # The standings and the six stage rankings, for every stage
        assert len(requested) == 7 * len(stages)
        return df

    def test_team_time_trial_has_no_individual_ranking(self) -> None:
        after_stage_1 = standings(
            ("1", "A", "04h 00' 00''"), ("2", "B", "04h 00' 10''")
        )
        after_stage_2 = standings(
            ("1", "A", "04h 30' 00''"), ("2", "B", "04h 30' 10''")
        )
        team_result = ranking_page(
            TEAM_HEADER,
            [
                ["1", "TEAM", "00h 30' 00''", "-"],
                ["2", "OTHER", "00h 30' 10''", "+ 00h 00' 10''"],
            ],
        )
        pages = {
            # Opening stage: its result and the standings are the same table
            ("1", "itg"): after_stage_1,
            ("1", "ite"): after_stage_1,
            # Team time trial: the individual page shows the standings
            ("2", "itg"): after_stage_2,
            ("2", "ite"): after_stage_2,
            ("2", "ete"): team_result,
            # A missing youth ranking also falls back to the standings
            ("2", "ije"): after_stage_2,
        }
        df = self.scrape(pages, [1, 2])
        kept = df.groupby(["Stages", "Ranking type"]).size().to_dict()
        assert kept == {
            (1, "Individual (Stage)"): 2,
            (2, "Team (Stage)"): 2,
        }

    def test_opening_exemption_moves_past_stages_without_standings(self) -> None:
        # No standings exist after the prologue, so stage 1 opens the race
        after_stage_1 = standings(
            ("1", "A", "04h 00' 00''"), ("2", "B", "04h 00' 10''")
        )
        pages = {("1", "itg"): after_stage_1, ("1", "ite"): after_stage_1}
        df = self.scrape(pages, [0, 1])
        assert df["Stages"].tolist() == [1, 1]
        assert set(df["Ranking type"]) == {"Individual (Stage)"}

    def test_real_combativity_table_is_kept(self) -> None:
        overall = standings(("1", "A", "08h 00' 00''"), ("2", "B", "08h 00' 05''"))
        combative = standings(("1", "C", "00h 00' 00''"), ("2", "D", "00h 00' 00''"))
        pages = {("2", "itg"): overall, ("2", "ice"): combative}
        df = self.scrape(pages, [1, 2])
        assert df["Ranking type"].tolist() == ["Combative (Stage)"] * 2
        assert df["Rider"].tolist() == ["C", "D"]

    def test_opening_stage_is_found_by_number_not_menu_order(self) -> None:
        # The 1987 stage menu lists stage 16 before the prologue
        prologue = standings(("1", "A", "00h 07' 06''"), ("2", "B", "00h 07' 10''"))
        after_16 = standings(("1", "A", "70h 00' 00''"), ("2", "B", "70h 01' 00''"))
        pages = {
            ("0", "itg"): prologue,
            ("0", "ite"): prologue,
            ("16", "itg"): after_16,
        }
        df = self.scrape(pages, [16, 0])
        assert df["Stages"].tolist() == [0, 0]
        assert df["Times"].iloc[0] == "00h 07' 06''"

    def test_standings_page_showing_the_stage_result(self) -> None:
        # 1956 stage 4: the standings page shows the 2h 56' stage result, so
        # the individual page is the same table but a real stage result
        after_3 = standings(("1", "A", "20h 00' 00''"), ("2", "B", "20h 00' 30''"))
        stage_4 = standings(("1", "B", "02h 56' 44''"), ("2", "A", "02h 56' 50''"))
        pages = {
            ("3", "itg"): after_3,
            ("4", "itg"): stage_4,
            ("4", "ite"): stage_4,
            # A missing youth ranking still falls back to that page
            ("4", "ije"): stage_4,
        }
        df = self.scrape(pages, [3, 4])
        assert df["Ranking type"].tolist() == ["Individual (Stage)"] * 2
        assert df["Times"].tolist() == ["02h 56' 44''", "02h 56' 50''"]

    @pytest.mark.parametrize(
        ("before", "result"),
        [
            # 1956 stage 3.1: a 225 km stage after two days of racing
            ("12h 05' 00''", "06h 34' 31''"),
            # 1938 stage 17.1, late in the race
            ("120h 00' 00''", "02h 27' 48''"),
        ],
    )
    def test_stage_result_well_ahead_of_the_standings_is_kept(
        self, before: str, result: str
    ) -> None:
        earlier = standings(("1", "A", before), ("2", "B", before))
        stage = standings(("1", "B", result), ("2", "A", result))
        pages = {("1", "itg"): earlier, ("2", "itg"): stage, ("2", "ite"): stage}
        df = self.scrape(pages, [1, 2])
        assert df["Stages"].tolist() == [2, 2]

    def test_standings_lowered_by_time_bonuses_are_dropped(self) -> None:
        # 1977 stage 7.2, a team time trial that only counted for bonuses:
        # the leader's time went from 44h 50' 43'' down to 44h 50' 40''
        after_71 = standings(("1", "A", "44h 50' 43''"), ("2", "B", "44h 51' 00''"))
        after_72 = standings(("1", "A", "44h 50' 40''"), ("2", "B", "44h 51' 00''"))
        pages = {
            ("7.1", "itg"): after_71,
            ("7.2", "itg"): after_72,
            ("7.2", "ite"): after_72,
        }
        assert self.scrape(pages, [7.1, 7.2]).empty

    def test_standings_without_times_are_dropped(self) -> None:
        # 1907 stage 9 (decided on points): three riders at 00h 00' 00''
        after_8 = standings(("1", "A", "90h 00' 00''"), ("2", "B", "91h 00' 00''"))
        no_times = standings(("1", "A", "00h 00' 00''"), ("2", "B", "00h 00' 00''"))
        pages = {
            ("8", "itg"): after_8,
            ("9", "itg"): no_times,
            ("9", "ite"): no_times,
        }
        assert self.scrape(pages, [8, 9]).empty


class TestWrongTableForRankingType:
    """A time table served as a points, climber or team ranking is dropped."""

    @pytest.mark.parametrize(
        ("name", "code"),
        [
            ("Points (Stage)", "ipe"),
            ("Climber (Stage)", "ime"),
            ("Team (Stage)", "ete"),
        ],
    )
    def test_individual_table_is_dropped(
        self, load_fixture: Callable[[str], str], name: str, code: str
    ) -> None:
        page = load_fixture("women_2025_stage5_individual.html.gz")
        assert Scraper._parse_ranking_rows(page, 5, name, code) == []

    def test_real_team_table_is_kept(self) -> None:
        page = ranking_page(
            TEAM_HEADER,
            [
                ["1", "TEAM", "12h 00' 00''", "-"],
                ["2", "OTHER", "12h 00' 10''", "+ 00h 00' 10''"],
            ],
        )
        rows = Scraper._parse_ranking_rows(page, 3, "Team (Stage)", "ete")
        assert [row["Team"] for row in rows] == ["TEAM", "OTHER"]

    def test_real_points_table_is_kept(self) -> None:
        page = ranking_page(
            POINTS_HEADER, [["1", "A", "TEAM", "50", ""], ["2", "B", "TEAM", "30", ""]]
        )
        rows = Scraper._parse_ranking_rows(page, 3, "Points (Stage)", "ipe")
        assert [row["Points"] for row in rows] == ["50", "30"]


def _cleanup(
    year: int,
    final: pd.DataFrame,
    stage_rankings: pd.DataFrame,
    stage_numbers: list[float] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    numbers = stage_numbers if stage_numbers is not None else [1]
    stages = pd.DataFrame(
        {
            "Year": year,
            "Stages": numbers,
            "Start": "x",
            "End": "y",
        }
    )
    return make_scraper()._cleanup(stages, final, stage_rankings, year, 3870)


class TestTimeRepairFor1997And2006:
    """From some rank on, the final classification of 1997 and 2006 prints
    the gap where the total time belongs. Only the final classification is
    repaired from the gaps; the stage rankings are correct as scraped."""

    def test_final_classification_is_rebuilt_from_the_gaps(self) -> None:
        final = pd.DataFrame(
            {
                "Rank": [1, 2, 3],
                "Rider": ["A", "B", "C"],
                # As on the 2006 page: the winner's gap is his own time, and
                # the times from rank 2 on are the gaps
                "Times": ["89h 40' 27''", "00h 00' 32''", "00h 01' 29''"],
                "Gap": ["+ 89h 40' 27''", "+ 00h 00' 32''", "+ 00h 01' 29''"],
            }
        )
        out, _, _ = _cleanup(2006, final, _as_all_rankings(final))
        winner = 89 * 3600 + 40 * 60 + 27
        assert out["TotalSeconds"].tolist() == [winner, winner + 32, winner + 89]
        assert out["GapSeconds"].tolist() == [0, 32, 89]

    def test_stage_rankings_keep_their_times(self) -> None:
        final = pd.DataFrame(
            {"Rank": [1], "Rider": ["A"], "Times": ["100h 30' 35''"], "Gap": ["-"]}
        )
        # The repair used to run over every stage table, rebuilding each
        # time from the first row of the file: here a combativity table
        stage = pd.DataFrame(
            {
                "Stages": [1, 5, 5],
                "Ranking type": [
                    "Combative (Stage)",
                    "Individual (Stage)",
                    "Individual (Stage)",
                ],
                "Rank": ["1", "1", "2"],
                "Rider": ["C", "A", "B"],
                "Times": ["00h 00' 00''", "04h 11' 00''", "04h 11' 10''"],
                "Gap": ["-", "-", "+ 00h 00' 10''"],
            }
        )
        _, out, _ = _cleanup(1997, final, stage)
        stage_5 = 4 * 3600 + 11 * 60
        assert out["TotalSeconds"].tolist() == [0, stage_5, stage_5 + 10]


class TestStageList:
    def test_joint_winners_count_as_one_stage(self) -> None:
        final = pd.DataFrame(
            {"Rank": [1], "Rider": ["A"], "Times": ["140h 00' 00''"], "Gap": ["-"]}
        )
        # 1938 stage 2 is listed twice, once for each joint winner
        out, all_rankings, _ = _cleanup(
            1938, final, _as_all_rankings(final), [1, 2, 2, 3]
        )
        assert out["Number of stages"].iloc[0] == 3
        assert all_rankings["Number of stages"].iloc[0] == 3

    def test_transfer_day_is_not_a_stage(self) -> None:
        soup = BeautifulSoup(
            "<select>"
            "<option>Stage 1 : Copenhague &gt; Copenhague</option>"
            "<option>Stage 1 : Transfert &gt; Transfert</option>"
            "<option>Stage 2 : Roskilde &gt; Nyborg</option>"
            "</select>",
            "html.parser",
        )
        df = make_scraper()._get_stages(soup, 2022, 3328)
        assert df["Stages"].tolist() == [1, 2]
        assert df["Start"].tolist() == ["Copenhague", "Roskilde"]

    def test_transfer_day_jersey_row_is_dropped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The jersey table lists stage 1 twice; the second row holds the
        # wearers after stage 2.
        table = (
            "<table><tr><th>Stages</th><th>Yellow Jersey</th></tr>"
            "<tr><td>1</td><td>Yves Lampaert</td></tr>"
            "<tr><td>1</td><td>Wout Van Aert</td></tr>"
            "<tr><td>2</td><td>Wout Van Aert</td></tr></table>"
        )
        monkeypatch.setattr(
            "letourdataset.scraper.requests.get",
            lambda url, **kwargs: SimpleNamespace(
                content=table.encode(), raise_for_status=lambda: None
            ),
        )
        scraper = make_scraper()
        scraper._headers = {}
        df = scraper._get_jersey_wearers("http://x/jerseys")
        assert df["Stages"].tolist() == [1, 2]
        assert df["Yellow Jersey"].tolist() == ["Yves Lampaert", "Wout Van Aert"]
