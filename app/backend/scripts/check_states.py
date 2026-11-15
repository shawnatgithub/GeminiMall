"""状态覆盖检查：4 图层 × 2 楼层，直接调用计算层。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import SessionLocal
from app.routers.mapstate import compute_map

db = SessionLocal()
for layer in ("leasing", "tc", "conditions", "punchlist"):
    for floor in ("L1", "B1"):
        r = compute_map(db, layer, floor, "admin")
        bs = r["summary"]["by_state"]
        unc = r["summary"]["unconfigured"]
        print(f"{layer:11s} {floor}: CRIT={bs['CRITICAL']:2d} DEL={bs['DELAYED']:2d} "
              f"WARN={bs['WARNING']:2d} PROG={bs['IN_PROGRESS']:2d} DONE={bs['COMPLETED']:2d} UNCFG={unc}")
db.close()