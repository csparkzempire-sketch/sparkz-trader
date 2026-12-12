"""
Command line for the news performance records (run from backend/):

  python -m app.news.perf.cli import-sessions      LIVE_CAPTURE records from data/news_intel/sessions/*.json
  python -m app.news.perf.cli import-csv <file>    RETROSPECTIVE records from a historical events CSV
  python -m app.news.perf.cli evaluate <key>       one event's assessment (JSON)
  python -m app.news.perf.cli check                record integrity (TAMPERED records listed)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.config import DATA_DIR
from app.news.perf.records import RecordStore, from_engine_session
from app.news.perf.replay import import_csv
from app.news.perf.service import Performance


def main(argv=None) -> int:
    a = list(sys.argv[1:] if argv is None else argv)
    store = RecordStore()
    if a[:1] == ["import-sessions"]:
        n = 0
        for p in sorted((DATA_DIR / "news_intel" / "sessions").glob("*.json")):
            sess = json.loads(p.read_text())
            if not sess.get("history"):
                continue
            r = store.append(from_engine_session(sess))
            print(f"{p.name}: LIVE_CAPTURE {r['record_id'][:12]}")
            n += 1
        print(f"{n} session(s) imported" if n else "no engine session with a decision history found")
        return 0
    if a[:1] == ["import-csv"] and len(a) == 2:
        for r in import_csv(Path(a[1]), store):
            print(f"{r['event']['key']}: RETROSPECTIVE {r['record_id'][:12]}")
        return 0
    if a[:1] == ["evaluate"] and len(a) == 2:
        print(json.dumps(Performance(store).evaluate(a[1]), indent=1, default=str))
        return 0
    if a[:1] == ["check"]:
        bad = store.tampered()
        print(f"{len(store.all())} records, {len(bad)} tampered")
        for r in bad:
            print("TAMPERED:", (r.get("event") or {}).get("key"), r.get("record_id"))
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
