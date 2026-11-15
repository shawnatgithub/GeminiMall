"""Excel 导出（§8.4，API-06）：按角色可见性过滤列，带时间戳文件名，写审计。"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..config import BUSINESS_TZ
from ..db import get_db
from ..excelio import export_workbook
from ..security import current_user

router = APIRouter(prefix="/api/export", tags=["export"])


@router.get("/excel")
def export_excel(user=Depends(current_user), db: Session = Depends(get_db)):
    data = export_workbook(db, user)
    ts = datetime.now(ZoneInfo(BUSINESS_TZ)).strftime("%Y%m%d_%H%M%S")
    fname = f"choukai_export_{user.role}_{ts}.xlsx"
    write_audit(db, object_type="export", object_id=fname, action="export",
                operator=user.username, after={"bytes": len(data), "role": user.role})
    db.commit()
    return Response(data,
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})