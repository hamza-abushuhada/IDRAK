import base64
import binascii
import csv
import io
import re

from ..cleaning.io import _decode, read_table
from .avatars import kind_of

MAX_FILES = 4
MAX_TOTAL = 3 * 1024 * 1024
MAX_TABLE_ROWS = 300
MAX_TEXT = 40_000
MAX_PDF_TOKENS = 100_000

TOO_LONG = {"en": "That PDF is too long for me to read in one go. Attach only the pages you need.",
            "ar": "ملف الـ PDF طويل كثير وما بقدر أقراه مرة وحدة. ارفق بس الصفحات اللي بتلزمك."}


class BadFile(ValueError):
    def __init__(self, en: str, ar: str):
        self.detail = {"en": en, "ar": ar}
        super().__init__(en)


def clean_name(name: str) -> str:
    return re.sub(r'[\s\x00-\x1f\x7f"<>\[\]]+', " ", name or "").strip()[:120] or "file"


AUDIO = ((b"OggS", 0, "audio/ogg"), (b"ID3", 0, "audio/mp3"), (b"ftyp", 4, "audio/m4a"), (b"WAVE", 8, "audio/wav"), (b"fLaC", 0, "audio/flac"))


def audio_type(data: bytes) -> str | None:
    if data[:1] == b"\xff" and data[1:2] in (b"\xfb", b"\xf3", b"\xf2"):
        return "audio/mp3"
    if data[:1] == b"\xff" and data[1:2] in (b"\xf1", b"\xf9"):
        return "audio/aac"
    return next((mime for mark, at, mime in AUDIO if data[at:at + len(mark)] == mark), None)


def _inline(media: str, data: bytes) -> dict:
    return {"inlineData": {"mimeType": media, "data": base64.b64encode(data).decode()}}


def _text(name: str, body: str, note: str = "") -> list[dict]:
    if len(body) > MAX_TEXT:
        body, note = body[:body.rfind("\n", 0, MAX_TEXT) + 1 or MAX_TEXT], "ONLY THE BEGINNING IS SHOWN"
    return [{"text": f'Attached file "{name}"{f" ({note})" if note else ""}:\n<file>\n{body}\n</file>'}]


def _table(name: str, data: bytes) -> list[dict] | None:
    headers, rows, sheets = read_table(name, data)
    if not headers:
        return None
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(headers)
    w.writerows(["" if v is None else v for v in r] for r in rows[:MAX_TABLE_ROWS])
    notes = [f"{len(rows)} rows"]
    if len(rows) > MAX_TABLE_ROWS:
        notes.append(f"ONLY THE FIRST {MAX_TABLE_ROWS} ROWS ARE SHOWN")
    if len(sheets) > 1:
        notes.append(f"first of {len(sheets)} sheets")
    return _text(name, out.getvalue(), ", ".join(notes))


def read_one(name: str, data: bytes) -> dict:
    name = clean_name(name)
    label = {"text": f'Attached file "{name}":'}
    photo = kind_of(data)
    if photo:
        return {"name": name, "kind": "image", "mime": photo[1], "blocks": [label, _inline(photo[1], data)]}
    if data.startswith(b"%PDF"):
        return {"name": name, "kind": "pdf", "mime": "application/pdf", "blocks": [label, _inline("application/pdf", data)]}
    sound = audio_type(data)
    if sound:
        return {"name": name, "kind": "audio", "mime": sound, "blocks": [label, _inline(sound, data)]}
    try:
        blocks = _table(name, data) or _text(name, _decode(data))
    except Exception:
        raise BadFile(f"I can't read “{name}”. Attach a photo, voice note, PDF, Excel or CSV file.",
                      f"ما قدرت أقرأ «{name}». ارفق صورة أو تسجيل أو PDF أو Excel أو CSV.") from None
    return {"name": name, "kind": "table", "mime": "application/octet-stream", "blocks": blocks}


def decode_all(files: list[tuple[str, str]]) -> list[tuple[str, bytes]]:
    if len(files) > MAX_FILES:
        raise BadFile(f"Attach up to {MAX_FILES} files at a time.", f"بتقدر ترفق لحد {MAX_FILES} ملفات مع بعض.")
    if sum(len(b) for _, b in files) > MAX_TOTAL * 4 / 3 + 4 * MAX_FILES:
        raise BadFile("These files are too large. Attach up to 3 MB at a time.", "الملفات كبيرة. ارفق لحد 3 ميغا مع بعض.")
    out = []
    for name, b64 in files:
        try:
            data = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError):
            data = b""
        if not data:
            raise BadFile(f"“{clean_name(name)}” is empty.", f"الملف «{clean_name(name)}» فاضي.")
        out.append((name, data))
    return out


def read_all(files: list[tuple[str, str]]) -> list[dict]:
    return [read_one(name, data) for name, data in decode_all(files)]


def with_files(msgs: list[dict], files: list[dict]) -> list[dict]:
    if not files:
        return msgs
    return [*msgs[:-1], {"role": "user", "parts": [*(b for f in files for b in f["blocks"]), *msgs[-1]["parts"]]}]


def names_of(events) -> list[str]:
    return [f["name"] for e in events or [] if e.get("type") == "files" for f in e.get("files", [])]
