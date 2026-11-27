import json
import logging
import urllib.error
import urllib.request
from time import time

from sqlalchemy import insert, or_, select, update

from src.config.resources import engine
from src.config.settings import PRINTER_URL
from src.constants.delivery_state import DeliveryState
from src.models.cases import cases
from src.models.deliveries import deliveries
from src.models.reviews import reviews
from src.models.runs import runs
from src.utils.serial import canonical_json
from . import audit

logger = logging.getLogger(__name__)

TIMEOUT = 5
BACKOFF_CAP = 30


def enqueue(db, run_id):
    """在签核事务内登记外发任务。每行独立状态，不维护推送水位：
    并发签核时先取号的批次可能晚入库，逐行扫描 pending 才能补送。"""
    db.execute(insert(deliveries).values(
        run_id=run_id, status=DeliveryState.PENDING, attempts=0, created_at=int(time())
    ))


def get(db, run_id):
    row = db.execute(select(deliveries).where(deliveries.c.run_id == run_id)).mappings().first()
    return dict(row) if row else None


def document(db, run_id):
    run = db.execute(
        select(runs, cases.c.code.label("case_code"), cases.c.title.label("case_title"))
        .join(cases, cases.c.id == runs.c.case_id).where(runs.c.id == run_id)
    ).mappings().first()
    review = db.execute(select(reviews).where(reviews.c.run_id == run_id)).mappings().first()
    result = run["result"] or {}
    return {
        "delivery_key": f"run-{run_id}",
        "run_id": run_id,
        "case_code": run["case_code"],
        "case_title": run["case_title"],
        "parameter": run["parameter"],
        "digest": run["digest"],
        "summary": result.get("summary"),
        "metrics": result.get("metrics"),
        "rows": result.get("rows"),
        "review": {"actor": review["actor"], "note": review["note"], "created_at": review["created_at"]},
    }


def dispatch_one():
    """推送一单到印务台。返回是否处理了一单（无论成败），失败已登记退避重试。"""
    now = int(time())
    with engine.begin() as db:
        row = db.execute(
            select(deliveries.c.run_id)
            .where(deliveries.c.status == DeliveryState.PENDING)
            .where(or_(deliveries.c.next_retry.is_(None), deliveries.c.next_retry <= now))
            .order_by(deliveries.c.run_id).limit(1).with_for_update(skip_locked=True)
        ).first()
        if row is None:
            return False
        run_id = row.run_id
        payload = document(db, run_id)
    try:
        answer = post(payload)
    except Exception as exc:  # 印务停收或回执丢失：登记退避，恢复后自动补送
        logger.warning("Delivery run-%s push failed: %s", run_id, exc)
        defer(run_id, friendly(exc))
        return True
    acknowledge(run_id, answer["receipt"])
    return True


def friendly(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return f"印务台应答异常（{exc.code}）"
    if isinstance(exc, (urllib.error.URLError, OSError)):
        return "印务台连接失败"
    return str(exc) or type(exc).__name__


def defer(run_id, error):
    with engine.begin() as db:
        attempts = db.scalar(
            select(deliveries.c.attempts)
            .where(deliveries.c.run_id == run_id, deliveries.c.status == DeliveryState.PENDING)
        )
        if attempts is None:
            return
        attempts += 1
        db.execute(update(deliveries).where(deliveries.c.run_id == run_id).values(
            attempts=attempts,
            last_error=error[:320],
            next_retry=int(time()) + min(2 ** min(attempts, 5), BACKOFF_CAP),
        ))


def acknowledge(run_id, receipt):
    with engine.begin() as db:
        changed = db.execute(
            update(deliveries)
            .where(deliveries.c.run_id == run_id, deliveries.c.status == DeliveryState.PENDING)
            .values(
                status=DeliveryState.SENT, receipt=receipt, sent_at=int(time()),
                attempts=deliveries.c.attempts + 1, last_error=None, next_retry=None,
            )
        )
        if changed.rowcount:
            audit.record(db, "deliver", "worker", "run", run_id)


def post(payload):
    request = urllib.request.Request(
        f"{PRINTER_URL}/intake/receipts", data=canonical_json(payload),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read())
