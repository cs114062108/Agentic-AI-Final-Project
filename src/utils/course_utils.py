from __future__ import annotations

import json
import re
from pathlib import Path

from src.utils import Logger, DATA_DIR

SNAPSHOT_PATH: Path = DATA_DIR / "raw_course_snapshot.json"

def _clean_text(value: object) -> str:
    """Safely normalize None, tabs, newlines, and extra whitespace."""
    if value is None:
        return ""
    text = str(value)
    text = re.sub(r"[\t\r\n]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def extract_department(course_id: str) -> str:
    """
    Extract department prefix from NTHU course ID.
    Rule: Skip the optional 5-digit semester prefix (e.g., '11510') and capture
    the leading uppercase alphabetic department code before course digits/spaces
    (e.g., '11510AES 450100' -> 'AES', '11510CS  135501' -> 'CS', 'CS 135501' -> 'CS').
    """
    cleaned_id = _clean_text(course_id).upper()
    match = re.match(r"^(?:\d{5})?\s*([A-Z]+)", cleaned_id)
    return match.group(1) if match else "UNKNOWN"

# Parse optional integer capacity fields safely
def _parse_int_or_str(val: object) -> int | str:
    cleaned = _clean_text(val)
    if not cleaned:
        return ""
    try:
        return int(float(cleaned))
    except (ValueError, TypeError):
        return cleaned

class _CourseCatalogCache:
    """Lazy-loaded in-memory index for cached NTHU course snapshot."""

    def __init__(self, snapshot_path: Path = SNAPSHOT_PATH):
        self.snapshot_path = snapshot_path
        self._courses: list[dict[str, object]] | None = None
        self._id_index: dict[str, dict[str, object]] = {}

    @staticmethod
    def normalize_id_key(course_id: str) -> str:
        return re.sub(r"\s+", "", _clean_text(course_id).upper())

    def ensure_loaded(self) -> list[dict[str, object]]:
        if self._courses is not None:
            return self._courses

        if not self.snapshot_path.exists():
            raise FileNotFoundError(
                f"Course snapshot not found at '{self.snapshot_path}'."
            )

        with self.snapshot_path.open("r", encoding="utf-8") as f:
            payload: dict[str, object] = json.load(f)

        raw_records = payload.get("records", [])
        courses: list[dict[str, object]] = []
        self._id_index.clear()

        for rec in raw_records:
            if not isinstance(rec, dict):
                continue

            course_id = _clean_text(rec.get("科號"))
            if not course_id:
                continue

            title_zh = _clean_text(rec.get("課程中文名稱"))
            title_en = _clean_text(rec.get("課程英文名稱"))
            credits_raw = _clean_text(rec.get("學分數"))
            room_time = _clean_text(rec.get("教室與上課時間"))
            cancel_note = _clean_text(rec.get("停開註記"))

            try:
                f_val = float(credits_raw)
                credits_val: int | float | str = int(f_val) if f_val.is_integer() else f_val
            except (ValueError, TypeError):
                credits_val = credits_raw

            normalized = {
                "course_id": course_id,
                "department": extract_department(course_id),
                "title_zh": title_zh,
                "title_en": title_en,
                "credits": credits_val,
                "capacity": _parse_int_or_str(rec.get("人限")),
                "freshman_reserved": _parse_int_or_str(rec.get("新生保留人數")),
                "ge_target": _clean_text(rec.get("通識對象")),
                "ge_category": _clean_text(rec.get("通識類別")),
                "language": _clean_text(rec.get("授課語言")),
                "note": _clean_text(rec.get("備註")),
                "cancelled": bool(cancel_note),
                "cancel_note": cancel_note,
                "room_time": room_time,
                "instructor": _clean_text(rec.get("授課教師")),
                "prerequisite_note": _clean_text(rec.get("擋修說明")),
                "enrollment_restriction": _clean_text(rec.get("課程限制說明")),
                "specialty_mapping": _clean_text(rec.get("第一二專長對應")),
                "program_mapping": _clean_text(rec.get("學分學程對應")),
                "no_add_drop_note": _clean_text(rec.get("不可加簽說明")),
                "required_elective_note": _clean_text(rec.get("必選修說明")),
            }
            
            courses.append(normalized)
            self._id_index[self.normalize_id_key(course_id)] = normalized

        self._courses = courses
        Logger.info(f"[CourseTools] Loaded {len(courses)} courses from '{self.snapshot_path}'")
        return self._courses

    def get_by_id(self, course_id: str) -> dict[str, object] | None:
        self.ensure_loaded()
        return self._id_index.get(self.normalize_id_key(course_id))

_catalog = _CourseCatalogCache()
