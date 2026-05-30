"""
gdt_writer.py — write GDT 2.10 files for PMS import (tomedo, Medistar, etc.)

GDT (Gerätedatenträger) is the de-facto German PMS interchange format.
Each record is one line:

    LLLFFFFCONTENT<CR><LF>

  LLL    = 3-digit record length INCLUDING LLL, FFFF, content and the trailing CRLF
  FFFF   = 4-digit field code (e.g. 8000, 3101, 6228)
  CONTENT = field value, encoded in the configured charset (ISO-8859-15 by default)

This module emits Satzart 6310 ("Daten einer Untersuchung übermitteln") which is
the right record type for sending a finished report into a PMS chart entry.

Patient assignment strategies:
  (A) Doctor opens the patient's chart in tomedo → tomedo auto-assigns whatever
      GDT file appears in the watched folder to that patient. Recommended default.
  (B) Filename encodes the patient ID — set `patient_in_filename=True` and pass
      `patient_id`. tomedo can then assign without the chart being open.

The module is self-contained — no external deps. Drop it next to app.py and import.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable


# ── GDT 2.10 record types ────────────────────────────────────────────────────
SATZART_SEND_RESULT = "6310"  # Daten einer Untersuchung übermitteln

# ── Default charset (GDT spec uses ISO-8859-15 for Western EU) ───────────────
DEFAULT_ENCODING = "iso-8859-15"


# Emoji / non-Latin glyphs the intake-app uses, mapped to text the doctor will
# actually see in the chart entry. Anything not in this table that the charset
# can't encode is replaced with "?" by Python's "replace" error handler.
_GLYPH_REPLACEMENTS = {
    "⚠": "ACHTUNG:",
    "⚠️": "ACHTUNG:",
    "✓": "OK",
    "✔": "OK",
    "•": "-",
    "→": "->",
    "←": "<-",
    "—": "-",
    "–": "-",
    "„": '"',
    "“": '"',
    "”": '"',
    "‚": "'",
    "‘": "'",
    "’": "'",
    "…": "...",
}


def _encode_for_gdt(text: str, encoding: str) -> bytes:
    """Encode text for a GDT field, replacing characters the charset can't hold.
    Uses a conservative ASCII fallback so we never produce a file the importer rejects."""
    # Normalize first — turns combined diacritics into precomposed forms
    text = unicodedata.normalize("NFC", text)
    # Replace known UI glyphs with text equivalents so they survive the encoding
    for src, dst in _GLYPH_REPLACEMENTS.items():
        if src in text:
            text = text.replace(src, dst)
    try:
        return text.encode(encoding)
    except UnicodeEncodeError:
        # Fallback for anything still unencodable
        return text.encode(encoding, errors="replace")


def _record(field_code: str, content: str, encoding: str) -> bytes:
    """Build one GDT record. Length includes everything (LLL + FFFF + content + CRLF)."""
    if len(field_code) != 4 or not field_code.isdigit():
        raise ValueError(f"GDT field code must be 4 digits: {field_code!r}")
    body = _encode_for_gdt(content, encoding)
    # length = 3 (LLL) + 4 (FFFF) + len(body) + 2 (CRLF)
    total_len = 3 + 4 + len(body) + 2
    if total_len > 999:
        raise ValueError(f"GDT record too long ({total_len} > 999) for field {field_code}")
    return f"{total_len:03d}{field_code}".encode("ascii") + body + b"\r\n"


def _date_ddmmyyyy(dt: datetime) -> str:
    return dt.strftime("%d%m%Y")


def _time_hhmmss(dt: datetime) -> str:
    return dt.strftime("%H%M%S")


def _split_into_lines(text: str, max_chars: int = 60) -> list[str]:
    """GDT field 6228 holds free text but each record is one line.
    Split paragraphs into reasonable line lengths so a chart entry renders cleanly.
    Preserve existing line breaks."""
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if not raw.strip():
            lines.append("")
            continue
        # Soft-wrap long lines at word boundaries
        words = raw.split(" ")
        cur = ""
        for w in words:
            candidate = (cur + " " + w).strip() if cur else w
            if len(candidate) > max_chars and cur:
                lines.append(cur)
                cur = w
            else:
                cur = candidate
        if cur:
            lines.append(cur)
    return lines


def _sanitize_filename_part(s: str) -> str:
    """Make a string safe for GDT filenames (ASCII, no spaces, no special chars)."""
    s = unicodedata.normalize("NFKD", s)
    s = s.encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^A-Za-z0-9_-]+", "", s)
    return s or "x"


# ── Public payload ──────────────────────────────────────────────────────────
@dataclass
class GDTPayload:
    """The data being sent into the PMS. Only `summary_text` is mandatory."""
    summary_text: str
    patient_first_name: str = ""
    patient_last_name: str = ""
    patient_birthdate: str = ""        # DDMMYYYY — leave blank if unknown
    patient_id: str = ""               # PMS-internal patient ID — leave blank if unknown
    patient_sex: str = ""              # "1"=male, "2"=female, "3"=diverse, ""=unknown
    exam_date: datetime = field(default_factory=datetime.now)
    test_id: str = "0001"              # internal test code on receiver side (PMS config)
    test_name: str = "KI-Vorab-Anamnese"

    # Helper to populate from "Vorname Nachname" or "Nachname, Vorname"
    @classmethod
    def from_full_name(cls, full_name: str, **kwargs) -> "GDTPayload":
        first, last = _split_name(full_name)
        return cls(patient_first_name=first, patient_last_name=last, **kwargs)


def _split_name(full_name: str) -> tuple[str, str]:
    """Split 'Vor- und Nachname' or 'Nachname, Vorname' into (first, last)."""
    name = (full_name or "").strip()
    if not name:
        return "", ""
    if "," in name:
        last, first = [p.strip() for p in name.split(",", 1)]
        return first, last
    parts = name.split()
    if len(parts) == 1:
        return "", parts[0]
    return " ".join(parts[:-1]), parts[-1]


# ── Public writer ──────────────────────────────────────────────────────────
def write_gdt_file(
    payload: GDTPayload,
    *,
    export_dir: Path,
    sender_id: str = "INTAKE",
    receiver_id: str = "TOMD",
    version: str = "02.10",
    encoding: str = DEFAULT_ENCODING,
    patient_in_filename: bool = False,
) -> Path:
    """Write a GDT 2.10 file into `export_dir` and return the written Path.

    Filename: ``<sender><receiver>_<patientID|name>_<YYYYMMDD-HHMMSS>.gdt``
    (the patient part is omitted if neither ID nor name is known)
    """
    export_dir = Path(export_dir)
    export_dir.mkdir(parents=True, exist_ok=True)

    records: list[bytes] = []

    def add(code: str, content: str) -> None:
        if content == "" or content is None:
            return
        records.append(_record(code, content, encoding))

    # ── Header ──
    add("8000", SATZART_SEND_RESULT)        # Satzart: examination data
    add("9218", version)                     # GDT version

    # Sender / receiver identification
    add("0103", receiver_id[:8])             # Empfänger-Kürzel
    add("0102", sender_id[:8])               # Sender-Kürzel

    # ── Patient ──
    add("3000", payload.patient_id)          # PMS-internal patient ID (optional)
    add("3101", payload.patient_last_name)
    add("3102", payload.patient_first_name)
    add("3103", payload.patient_birthdate)   # DDMMYYYY
    add("3110", payload.patient_sex)         # 1/2/3 or blank

    # ── Test / examination metadata ──
    add("8410", payload.test_id)             # Test-Ident
    add("8411", payload.test_name)           # Test-Bezeichnung
    add("6200", _date_ddmmyyyy(payload.exam_date))
    add("6201", _time_hhmmss(payload.exam_date))

    # ── Free-text result body — one 6228 record per line ──
    for line in _split_into_lines(payload.summary_text, max_chars=60):
        add("6228", line)

    # ── Build filename ──
    timestamp = payload.exam_date.strftime("%Y%m%d-%H%M%S")
    name_token = ""
    if patient_in_filename:
        if payload.patient_id:
            name_token = _sanitize_filename_part(payload.patient_id)
        else:
            name_token = _sanitize_filename_part(
                f"{payload.patient_last_name}-{payload.patient_first_name}".strip("-")
            )
    parts = [_sanitize_filename_part(sender_id), _sanitize_filename_part(receiver_id)]
    if name_token:
        parts.append(name_token)
    parts.append(timestamp)
    filename = "_".join(p for p in parts if p) + ".gdt"

    path = export_dir / filename
    with path.open("wb") as f:
        for rec in records:
            f.write(rec)
    return path
