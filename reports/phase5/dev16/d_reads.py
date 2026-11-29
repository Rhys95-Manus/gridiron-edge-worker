"""Read-only replay: rerun the Phase 5 extraction (sim_job.extract_sim_season) for every season the
D refit extracted, into a scratch folder, and print every dataset version the Reader recorded,
plus a check that the replay's digest equals the refit's done.json digest (same reads).
Usage: uv run python reports/phase5/dev16/d_reads.py <scratch dir>"""

import datetime as dt
import json
import sys
from pathlib import Path

from ge.fit.history import Reader
from ge.fit.sim_job import WORK_ROOT, extract_sim_season
from ge.ingest.raw import DATA_ROOT
from ge.store.holdout import Window

AS_OF = dt.datetime(2026, 10, 24, tzinfo=dt.UTC)
scratch = Path(sys.argv[1])
work = WORK_ROOT / "v5" / "sim"
seasons = sorted(int(p.name.split("=")[1]) for p in work.glob("season=*"))
print("seasons in the refit work folder:", seasons)
labels: set[str] = set()
for s in seasons:
    r = Reader(DATA_ROOT, Window.live(), AS_OF)
    extract_sim_season(r, s, scratch / f"season={s}")
    refit = json.loads((work / f"season={s}" / "done.json").read_text())["digest"]
    print(f"season {s}: {len(r.read)} versions read; digest matches the refit: {r.digest() == refit}")
    labels |= {x.split(" ")[0] for x in r.read}
print("\nevery dataset version read (label):")
for x in sorted(labels):
    print("  ", x)
print("any label naming 2025:", any("2025" in x for x in labels))
