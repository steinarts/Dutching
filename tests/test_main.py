import sys

import main as analyzer


def test_save_db_persists_events_when_analysis_finds_nothing(monkeypatch):
    events = [object()]
    saved = []
    monkeypatch.setattr(sys, "argv", ["main.py", "--save-db"])
    monkeypatch.setattr(analyzer, "fetch_events_with_markets", lambda _: events)
    monkeypatch.setattr(analyzer, "analyze_event", lambda *args, **kwargs: [])
    monkeypatch.setattr(analyzer, "print_summary", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        analyzer,
        "_persist",
        lambda database_url, saved_events, findings: saved.append(
            (database_url, saved_events, findings)
        ),
    )

    analyzer.main()

    assert saved == [(None, events, [])]
