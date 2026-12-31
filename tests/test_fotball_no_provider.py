from io import BytesIO
import sqlite3
from zipfile import ZipFile

import match_results
from models import Event
from results.fotball_no_provider import (
    competition_code_for_tournament,
    parse_calendar_xlsx,
)
from results_cache import get_candidate_matches, upsert_normalized_rows
from scripts.import_fotball_no_results import (
    _has_home_away,
    _same_competition,
    _tournament_for_event,
)


def _calendar_xlsx(rows):
    shared = []
    indexes = {}
    for row in rows:
        for value in row:
            if value not in indexes:
                indexes[value] = len(shared)
                shared.append(value)

    strings = "".join(
        f'<si><t>{value}</t></si>'
        for value in shared
    )
    shared_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'{strings}</sst>'
    )
    row_xml = []
    for row_number, row in enumerate(rows, start=1):
        cells = "".join(
            f'<c r="{chr(65 + column)}{row_number}" t="s">'
            f'<v>{indexes[value]}</v></c>'
            for column, value in enumerate(row)
        )
        row_xml.append(f'<row r="{row_number}">{cells}</row>')
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(row_xml)}</sheetData></worksheet>'
    )

    result = BytesIO()
    with ZipFile(result, "w") as workbook:
        workbook.writestr("xl/sharedStrings.xml", shared_xml)
        workbook.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return result.getvalue()


def test_parse_calendar_xlsx_normalizes_finished_scores_and_ignores_unplayed():
    workbook = _calendar_xlsx([
        [
            "Runde", "Dato", "Dag", "Tid", "Hjemmelag", "Resultat",
            "Bortelag", "Bane", "Turnering", "Kampnummer", "Spillform",
        ],
        [
            "1", "46095.666666666664", "lørdag", "16:00", "HamKam",
            "2 - 1", "Viking", "Briskeby", "Eliteserien", "99120001001",
            "11 MOT 11",
        ],
        [
            "1", "46096.708333333336", "søndag", "17:00", "Molde", "",
            "Brann", "Aker stadion", "Eliteserien", "99120001002",
            "11 MOT 11",
        ],
    ])

    matches = parse_calendar_xlsx(
        workbook,
        fetched_at="2026-12-31T12:00:00+00:00",
    )

    assert matches == [{
        "fd_match_id": 99120001001,
        "competition_code": "NES",
        "utc_date": "2026-03-14T15:00:00+00:00",
        "status": "FINISHED",
        "home_name": "HamKam",
        "away_name": "Viking",
        "home_goals": 2,
        "away_goals": 1,
        "season_start": None,
        "season_end": None,
        "last_updated": None,
        "fetched_at": "2026-12-31T12:00:00+00:00",
        "provider": "fotball.no",
        "tournament_name": "Eliteserien",
    }]


def test_importer_matches_tournament_names_with_country_prefix():
    assert _same_competition(
        "Eliteserien",
        "Norge - Eliteserien",
    )
    assert not _same_competition(
        "Eliteserien",
        "England - Premier League",
    )


def test_non_match_special_events_are_not_treated_as_fixtures():
    assert not _has_home_away("Eliteserie-spesialer")
    assert not _has_home_away("OBOS-Ligaen 2026")
    assert _has_home_away("Bodø/Glimt - Viking")


def test_importer_only_matches_events_within_tournament_result_dates():
    date_ranges = {"NM menn 2026": ("2025-08-13", "2026-05-09")}

    assert _tournament_for_event(
        {
            "tournament_name": "NM Menn",
            "start_time": "2026-05-09T15:00:00+00:00",
        },
        date_ranges,
    ) == "NM menn 2026"
    assert _tournament_for_event(
        {
            "tournament_name": "NM Menn",
            "start_time": "2026-08-26T16:00:00+00:00",
        },
        date_ranges,
    ) is None


def test_tournament_codes_keep_eliteserien_and_other_league_names():
    assert competition_code_for_tournament("Eliteserien") == "NES"
    assert competition_code_for_tournament("OBOS-ligaen") == "OBOS-ligaen"


def test_candidate_match_query_can_be_limited_to_one_provider():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE fd_matches (
            fd_match_id INTEGER, competition_code TEXT, utc_date TEXT,
            status TEXT, home_name TEXT, away_name TEXT, provider TEXT
        )
    """)
    conn.executemany(
        "INSERT INTO fd_matches VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (1, "NES", "2026-03-14T15:00:00+00:00", "FINISHED",
             "HamKam", "Viking", "api-sports"),
            (2, "NES", "2026-03-14T15:00:00+00:00", "FINISHED",
             "HamKam", "Viking", "fotball.no"),
        ],
    )

    matches = get_candidate_matches(
        conn,
        "2026-03-14T15:00:00+00:00",
        competition_code="NES",
        provider="fotball.no",
    )

    assert [match["fd_match_id"] for match in matches] == [2]


def test_upsert_corrects_competition_code_for_same_provider():
    conn = sqlite3.connect(":memory:")
    conn.execute("""
        CREATE TABLE fd_matches (
            fd_match_id INTEGER PRIMARY KEY,
            competition_code TEXT NOT NULL,
            utc_date TEXT NOT NULL,
            status TEXT NOT NULL,
            home_name TEXT NOT NULL,
            away_name TEXT NOT NULL,
            home_goals INTEGER,
            away_goals INTEGER,
            season_start TEXT,
            season_end TEXT,
            last_updated TEXT,
            fetched_at TEXT NOT NULL,
            provider TEXT NOT NULL
        )
    """)
    conn.execute(
        """
        INSERT INTO fd_matches
            (fd_match_id, competition_code, utc_date, status,
             home_name, away_name, home_goals, away_goals, fetched_at,
             provider)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            99120001001, "NFF", "2026-10-30T18:00:00+00:00", "FINISHED",
            "Bodø/Glimt", "Viking", 3, 2, "2026-12-31T12:00:00+00:00",
            "fotball.no",
        ),
    )

    upsert_normalized_rows(conn, [{
        "fd_match_id": 99120001001,
        "competition_code": "NES",
        "utc_date": "2026-10-30T18:00:00+00:00",
        "status": "FINISHED",
        "home_name": "Bodø/Glimt",
        "away_name": "Viking",
        "home_goals": 3,
        "away_goals": 2,
        "fetched_at": "2026-12-31T13:00:00+00:00",
        "provider": "fotball.no",
    }])

    row = conn.execute(
        "SELECT competition_code, provider FROM fd_matches "
        "WHERE fd_match_id = ?",
        (99120001001,),
    ).fetchone()

    assert row == ("NES", "fotball.no")


def test_linker_passes_provider_filter_to_candidate_lookup(monkeypatch):
    lookup = []
    monkeypatch.setattr(
        match_results,
        "get_candidate_matches",
        lambda *args, **kwargs: lookup.append((args, kwargs)) or [],
    )

    match_results.link_nt_event_to_fd_match(
        object(),
        Event("event-1", "HamKam - Viking", "2026-03-14T15:00:00+00:00"),
        competition_code="NES",
        provider="fotball.no",
    )

    assert lookup[0][1]["provider"] == "fotball.no"
