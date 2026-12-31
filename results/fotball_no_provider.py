"""Parse match results from manually downloaded Fotball.no Excel exports."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from io import BytesIO
from zipfile import BadZipFile, ZipFile
import xml.etree.ElementTree as ET

import pytz


_PROVIDER = "fotball.no"
_MAX_WORKBOOK_BYTES = 10_000_000
_EXCEL_EPOCH = datetime(1899, 12, 30)
_XML_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_SCORE_RE = re.compile(r"^\s*(\d+)\s*[-–]\s*(\d+)\s*$")
_CELL_REF_RE = re.compile(r"^([A-Z]+)\d+$")
_OSLO = pytz.timezone("Europe/Oslo")


def competition_code_for_tournament(tournament_name: str) -> str:
    """Return the dashboard's canonical code for known Norwegian leagues."""
    normalized = " ".join(re.findall(r"[^\W_]+", tournament_name.casefold()))
    if normalized == "eliteserien":
        return "NES"
    return tournament_name.strip()


def _shared_strings(workbook: ZipFile) -> list[str]:
    entry = workbook.NameToInfo.get("xl/sharedStrings.xml")
    if entry is None:
        return []
    root = ET.fromstring(workbook.read(entry))
    return [
        "".join(text.text or "" for text in item.findall(f".//{{{_XML_NS}}}t"))
        for item in root.findall(f"{{{_XML_NS}}}si")
    ]


def _cell_value(cell: ET.Element, shared_strings: list[str]) -> str:
    cell_type = cell.get("t")
    if cell_type == "inlineStr":
        return "".join(
            text.text or ""
            for text in cell.findall(f".//{{{_XML_NS}}}t")
        )

    value = cell.find(f"{{{_XML_NS}}}v")
    if value is None or value.text is None:
        return ""
    if cell_type == "s":
        try:
            return shared_strings[int(value.text)]
        except (IndexError, ValueError) as exc:
            raise ValueError("Fotball.no workbook has an invalid string index.") from exc
    return value.text


def _parse_excel_date(value: str) -> date:
    try:
        return (_EXCEL_EPOCH + timedelta(days=float(value))).date()
    except ValueError:
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"Invalid date in Fotball.no workbook: {value!r}.") from exc


def _parse_excel_time(value: str) -> time:
    try:
        return time.fromisoformat(value)
    except ValueError:
        try:
            seconds = round((float(value) % 1) * 24 * 60 * 60)
        except ValueError as exc:
            raise ValueError(
                f"Invalid kickoff time in Fotball.no workbook: {value!r}."
            ) from exc
        seconds %= 24 * 60 * 60
        return time(seconds // 3600, (seconds % 3600) // 60, seconds % 60)


def parse_calendar_xlsx(
    content: bytes,
    fetched_at: str | None = None,
) -> list[dict]:
    """Parse completed matches from a Fotball.no tournament calendar."""
    if len(content) > _MAX_WORKBOOK_BYTES:
        raise ValueError("Fotball.no workbook exceeded the 10 MB size limit.")

    try:
        workbook = ZipFile(BytesIO(content))
    except BadZipFile as exc:
        raise ValueError("The supplied file is not a valid Excel workbook.") from exc

    with workbook:
        sheets = sorted(
            name
            for name in workbook.namelist()
            if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")
        )
        if not sheets:
            raise ValueError("Fotball.no workbook does not contain a worksheet.")

        shared_strings = _shared_strings(workbook)
        root = ET.fromstring(workbook.read(sheets[0]))
        worksheet_rows = root.findall(
            f".//{{{_XML_NS}}}sheetData/{{{_XML_NS}}}row"
        )
        if not worksheet_rows:
            raise ValueError("Fotball.no workbook contains no match rows.")

        rows: list[dict[str, str]] = []
        for row in worksheet_rows:
            values = {}
            for cell in row.findall(f"{{{_XML_NS}}}c"):
                reference = _CELL_REF_RE.match(cell.get("r", ""))
                if reference:
                    values[reference.group(1)] = _cell_value(
                        cell, shared_strings
                    )
            rows.append(values)

    headers = {
        value.strip(): column
        for column, value in rows[0].items()
    }
    required = {
        "Dato", "Tid", "Hjemmelag", "Resultat", "Bortelag", "Turnering",
        "Kampnummer",
    }
    missing = required - headers.keys()
    if missing:
        raise ValueError(
            "Fotball.no workbook is missing columns: "
            + ", ".join(sorted(missing))
        )

    fetched_at = fetched_at or datetime.now(timezone.utc).isoformat()
    matches = []
    seen_ids: set[int] = set()
    for row in rows[1:]:
        score_match = _SCORE_RE.fullmatch(row.get(headers["Resultat"], ""))
        if not score_match:
            continue

        try:
            match_id = int(float(row[headers["Kampnummer"]]))
            home_name = row[headers["Hjemmelag"]].strip()
            away_name = row[headers["Bortelag"]].strip()
            tournament_name = row[headers["Turnering"]].strip()
            kickoff_local = datetime.combine(
                _parse_excel_date(row[headers["Dato"]]),
                _parse_excel_time(row[headers["Tid"]]),
            )
            kickoff_utc = (
                _OSLO.localize(kickoff_local, is_dst=None)
                .astimezone(timezone.utc)
                .isoformat()
            )
        except (
            KeyError,
            TypeError,
            ValueError,
            pytz.exceptions.InvalidTimeError,
        ) as exc:
            raise ValueError(
                "Fotball.no workbook contains an invalid completed match row."
            ) from exc

        if (
            match_id <= 0
            or not home_name
            or not away_name
            or not tournament_name
        ):
            raise ValueError(
                "Fotball.no workbook contains a completed match without "
                "an ID, teams, or tournament."
            )
        if match_id in seen_ids:
            raise ValueError(
                f"Fotball.no workbook contains duplicate match ID {match_id}."
            )
        seen_ids.add(match_id)

        matches.append({
            "fd_match_id": match_id,
            "competition_code": competition_code_for_tournament(
                tournament_name
            ),
            "utc_date": kickoff_utc,
            "status": "FINISHED",
            "home_name": home_name,
            "away_name": away_name,
            "home_goals": int(score_match.group(1)),
            "away_goals": int(score_match.group(2)),
            "season_start": None,
            "season_end": None,
            "last_updated": None,
            "fetched_at": fetched_at,
            "provider": _PROVIDER,
            "tournament_name": tournament_name,
        })
    return matches
