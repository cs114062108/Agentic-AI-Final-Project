from __future__ import annotations

import json

from src.extension import ExtensionEngine, ToolCog
from src.utils import Logger, ToolType
from src.utils.course_utils import _clean_text, extract_department, _catalog

cog: ToolCog[ToolType] = ToolCog("course_tool_cog")

@cog.tool()
def search_courses(
    query: str = "",
    department: str = "",
    limit: int = 5,
) -> str:
    """
    Search active university courses by keyword (in Chinese/English title or course ID)
    and/or department code (e.g. CS, EE, EECS, GE). Returns a small list of matching courses.
    """
    try:
        courses = _catalog.ensure_loaded()
    except Exception as err:
        Logger.warning(f"[CourseTools] Failed loading snapshot: {err}")
        return json.dumps({"status": "error", "message": str(err)}, ensure_ascii=False)

    q = _clean_text(query).lower()
    dept = _clean_text(department).upper()
    safe_limit = max(1, min(int(limit) if isinstance(limit, int) else 5, 8))

    if not q and not dept:
        return json.dumps(
            {
                "status": "error",
                "message": "Provide at least a non-empty 'query' or 'department'.",
                "results": [],
            },
            ensure_ascii=False,
        )

    matches: list[dict[str, object]] = []
    for c in courses:
        if c["cancelled"]:
            continue
        if dept and c["department"] != dept:
            continue
        if q:
            searchable = f"{c['course_id']} {c['title_zh']} {c['title_en']}".lower()
            if q not in searchable:
                continue

        matches.append(
            {
                "course_id": c["course_id"],
                "department": c["department"],
                "title_zh": c["title_zh"],
                "title_en": c["title_en"],
                "credits": c["credits"],
            }
        )
        if len(matches) >= safe_limit:
            break

    result_payload = {
        "status": "ok",
        "query": query,
        "department": dept or None,
        "returned_count": len(matches),
        "results": matches,
    }
    return json.dumps(result_payload, ensure_ascii=False)

@cog.tool()
def get_course(course_id: str) -> str:
    """
    Retrieve full details for a single course by exact course_id, including credits,
    instructor, language, room/time, capacity, prerequisites, enrollment restrictions,
    GE category/target, specialty/program mappings, required/elective notes, and
    cancellation status.
    """
    cleaned_id = _clean_text(course_id)
    if not cleaned_id:
        return json.dumps(
            {"status": "error", "message": "Empty course_id provided.", "course": None},
            ensure_ascii=False,
        )

    try:
        course = _catalog.get_by_id(cleaned_id)
    except Exception as err:
        return json.dumps({"status": "error", "message": str(err)}, ensure_ascii=False)

    if course is None:
        return json.dumps(
            {
                "status": "not_found",
                "message": f"No course found matching exact ID '{cleaned_id}'.",
                "course": None,
            },
            ensure_ascii=False,
        )

    return json.dumps({"status": "ok", "course": course}, ensure_ascii=False)


# -- Setup --
def setup(engine: ExtensionEngine):
    engine.add_cog(cog)


if __name__ == "__main__":
    cog.show()
    
    print("\n--- Testing Department Extraction ---")
    sample_ids = ["11510AES 450100", "11510CS  135501", "11510EECS201000", "GE 101000"]
    for cid in sample_ids:
        print(f"  {cid!r} -> {extract_department(cid)!r}")

    print("\n--- Testing search_courses(query='環境微生物', department='AES') ---")
    print(search_courses(query="環境微生物", department="AES", limit=3))

    print("\n--- Testing get_course('11520CS  471000') ---")
    print(get_course("11520CS  471000"))
    
    print("\n--- Testing search_courses(query='人工智慧', department='AIA') ---")
    print(search_courses(query="人工智慧", department="AIA", limit=3))

    print("\n--- Testing get_course('UNKNOWN999') ---")
    print(get_course("UNKNOWN999"))
