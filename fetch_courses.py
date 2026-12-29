from __future__ import annotations

import os
import json
import ssl
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

from src.utils import Logger

# NTHU Office of Academic Affairs public course data JSON endpoint
NTHU_OPEN_COURSE_URL = (
    "https://www.ccxp.nthu.edu.tw/ccxp/INQUIRE/JH/OPENDATA/open_course_data.json"
)
ROOT = Path(os.path.abspath(".")).resolve()
DATA_DIR = ROOT / "dat"
DATA_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_PATH = DATA_DIR / "raw_course_snapshot.json"

def fetch_and_save_course_snapshot(
    url: str = NTHU_OPEN_COURSE_URL,
    output_path: Path = OUTPUT_PATH,
) -> dict[str, object]:
    """
    Fetch NTHU public course JSON data via HTTP GET, save it locally as a
    snapshot along with retrieval timestamp, source URL, and record count,
    and print a single real record for inspection.
    """
    Logger.info(f"[Course Fetch] Sending HTTP GET request to:\n       {url}")

    # Set User-Agent to avoid server rejection and handle potential SSL chain issues
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (NTHU-Course-Agent-Lab/1.0)",
            "Accept": "application/json",
        },
        method="GET",
    )

    try:
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                raw_bytes = response.read()
        except urllib.error.URLError as ssl_err:
            # Fallback to an unverified SSL context if certificate chain verification fails
            if isinstance(ssl_err.reason, ssl.SSLCertVerificationError):
                Logger.warning("[Course Fetch] SSL certificate verification failed; retrying with unverified SSL context...")
                unverified_ctx = ssl._create_unverified_context()
                with urllib.request.urlopen(
                    req, timeout=30, context=unverified_ctx
                ) as response:
                    raw_bytes: bytes = response.read()
            else:
                raise

        # Handle potential UTF-8 BOM
        raw_text = raw_bytes.decode("utf-8-sig")
        records = json.loads(raw_text)

        if not isinstance(records, list):
            raise ValueError(f"Expected response format to be a list, got: {type(records).__name__}")

    except Exception as err:
        Logger.error(f"[Course Fetch] Failed to download or parse course data ({err.__class__.__name__}): {err}")
        raise

    # Record ISO-8601 timestamp in Taiwan Standard Time (UTC+8)
    tw_tz = timezone(timedelta(hours=8))
    retrieved_at = datetime.now(tw_tz).isoformat()

    # Package required lab metadata and raw course records
    snapshot_payload: dict[str, object] = {
        "source_url": url,
        "retrieved_at": retrieved_at,
        "record_count": len(records),
        "records": records,
    }

    # Ensure data/ directory exists and write JSON snapshot
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        json.dump(snapshot_payload, f, indent=2, ensure_ascii=False)

    Logger.info(f"[SUCCESS] Snapshot successfully saved to: {output_path.resolve()}")
    Logger.info(f"[META]    Source URL   : {snapshot_payload['source_url']}")
    Logger.info(f"[META]    Retrieved At : {snapshot_payload['retrieved_at']}")
    Logger.info(f"[META]    Record Count : {snapshot_payload['record_count']} records")

    # Per instructions: inspect only one real record rather than printing the entire dataset
    if records:
        print("\n[INSPECT] First real course record:")
        print(json.dumps(records[0], indent=2, ensure_ascii=False))

    return snapshot_payload


if __name__ == "__main__":
    fetch_and_save_course_snapshot()
