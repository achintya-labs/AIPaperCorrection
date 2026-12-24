"""Moodle's offline grading worksheet (CSV) and feedback-file ZIPs. No database here: routes/moodle.py feeds it.

The worksheet is edited in place: only the "Grade" and "Feedback comments" cells of rows that get a grade change, everything else
(including "Last modified (grade)", which Moodle checks on upload) goes back exactly as it was read."""

import csv
import html
import io
import re
from dataclasses import dataclass

# Moodle's "100 MB" may mean 100 MiB; the decimal figure fits under either.
ZIP_LIMIT = 100 * 1000 * 1000

# Never guessed as the column holding the student id: "Participant 1234" and dates could match numeric roll numbers by chance.
_NOT_ID_COLUMNS = ("identifier", "status", "grade", "maximum grade", "grade can be changed", "feedback comments", "marking workflow state")
_PREFERRED = ("id number", "email address", "full name", "username")


class WorksheetError(ValueError):
    """The upload is not a Moodle grading worksheet; the message is for the user."""


@dataclass
class Worksheet:
    columns: list[str]
    rows: list[list[str]]  # each padded to len(columns)
    bom: bool
    newline: str

    def index(self, name: str) -> int | None:
        wanted = name.strip().lower()
        return next((i for i, c in enumerate(self.columns) if c.strip().lower() == wanted), None)

    def cell(self, row: list[str], name: str) -> str:
        i = self.index(name)
        return "" if i is None else row[i]


def parse(data: bytes) -> Worksheet:
    bom = data.startswith(b"\xef\xbb\xbf")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise WorksheetError("The worksheet is not a UTF-8 CSV file") from None
    try:
        table = [r for r in csv.reader(io.StringIO(text, newline=""), strict=True) if r]
    except csv.Error as e:
        raise WorksheetError(f"The worksheet is not a valid CSV file: {e}") from e
    if not table:
        raise WorksheetError("The worksheet is empty")
    columns = table[0]
    ws = Worksheet(columns, [r + [""] * (len(columns) - len(r)) for r in table[1:]], bom, "\r\n" if "\r\n" in text else "\n")
    missing = [c for c in ("Identifier", "Grade") if ws.index(c) is None]
    if missing:
        raise WorksheetError(f"This is not a Moodle grading worksheet: no column named {' or '.join(missing)}")
    return ws


def serialize(ws: Worksheet) -> bytes:
    out = io.StringIO(newline="")
    w = csv.writer(out, lineterminator=ws.newline)
    w.writerow(ws.columns)
    w.writerows(ws.rows)
    return out.getvalue().encode("utf-8-sig" if ws.bom else "utf-8")


def find_student(value: str, ids: dict[str, str]) -> str | None:
    """The student id this cell names: the whole cell, the part before @ of an address, or one word of it ("Asha Rao 21CS001").
    `ids` maps lower-cased id -> id. Two different ids in one cell is nobody."""
    v = value.strip().lower()
    if not v:
        return None
    if v in ids:
        return ids[v]
    if "@" in v and v.split("@", 1)[0] in ids:
        return ids[v.split("@", 1)[0]]
    found = {ids[w] for w in re.split(r"[\s,;()\[\]<>]+", v) if w in ids}
    return found.pop() if len(found) == 1 else None


def detect_match_column(ws: Worksheet, ids: dict[str, str]) -> str | None:
    """The column naming the most students of the exam; ties go to the usual id columns, then to the leftmost."""
    best, best_key = None, (0, 0)
    for i, column in enumerate(ws.columns):
        name = column.strip().lower()
        if name in _NOT_ID_COLUMNS or name.startswith("last modified"):
            continue
        hits = len({find_student(r[i], ids) for r in ws.rows} - {None})
        key = (hits, len(_PREFERRED) - _PREFERRED.index(name) if name in _PREFERRED else 0)
        if hits and key > best_key:
            best, best_key = column, key
    return best


def parse_grade(cell: str) -> float | None:
    """A worksheet grade cell: None when empty. Raises ValueError for anything that is not a number (scale grading)."""
    s = cell.strip()
    if s in ("", "-"):
        return None
    return float(s.replace(",", "."))


def feedback_html(questions: list[tuple[str, float, float, str]]) -> str:
    """(number, score, max, feedback) per question -> the HTML Moodle shows as the feedback comment."""
    lines = []
    for number, score, max_points, text in questions:
        body = html.escape(text.strip(), quote=False).replace("\r\n", "\n").replace("\n", "<br>")
        lines.append(f"Q{html.escape(number, quote=False)} ({score:g}/{max_points:g}){': ' + body if body else ''}")
    return "<br>".join(lines)


def participant_number(identifier: str) -> str | None:
    found = re.findall(r"\d+", identifier)
    return found[-1] if found else None


def feedback_filename(full_name: str, participant: str, stem: str) -> str:
    """`<full name>_<participant>_assignsubmission_file_<file>`: Moodle splits on the first four underscores, so the name has none."""
    name = " ".join(re.sub(r"[_/\\\x00-\x1f]+", " ", full_name).split()).lstrip(".") or "Participant"
    return f"{name[:100]}_{participant}_assignsubmission_file_{stem}.pdf"


def entry_size(name: str, size: int) -> int:
    """Bytes one stored (uncompressed) file adds to a ZIP: local header, central directory entry, the name twice, the data."""
    return size + 30 + 46 + 2 * len(name.encode())


def split_parts(sizes: list[tuple[str, int]], limit: int = ZIP_LIMIT) -> tuple[list[list[int]], list[int]]:
    """Fill ZIPs in order. Returns (parts, each a list of positions in `sizes`; positions too big for any ZIP)."""
    parts: list[list[int]] = []
    too_large: list[int] = []
    used = 0
    for i, (name, size) in enumerate(sizes):
        add = entry_size(name, size)
        if add + 22 > limit:  # 22: end-of-archive record
            too_large.append(i)
            continue
        if not parts or used + add > limit:
            parts.append([])
            used = 22
        parts[-1].append(i)
        used += add
    return parts, too_large
