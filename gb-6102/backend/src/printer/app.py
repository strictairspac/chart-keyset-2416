"""海图印务台核收单接收台。

独立于发行处工作库的接收端：以 delivery_key 幂等登记，重复推送不重复登记，
仍返回首次登记时签发的回执。PRINTER_DROP_FIRST=true 时模拟「回执丢失」：
登记成功后首单响应 503，发行处重试时按原回执返回。
"""
import os
from contextlib import asynccontextmanager
from time import time

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import (BigInteger, Column, Integer, MetaData, String, Table, Text,
                        create_engine, func, insert, select)
from sqlalchemy.exc import IntegrityError

DB_PATH = os.environ.get("PRINTER_DB", "/var/lib/printer/intake.db")
DROP_FIRST = os.environ.get("PRINTER_DROP_FIRST", "false").lower() == "true"

metadata = MetaData()
intake = Table(
    "intake", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("delivery_key", String(64), unique=True, nullable=False),
    Column("run_id", Integer, nullable=False, index=True),
    Column("receipt", String(32), nullable=True),
    Column("document", Text, nullable=False),
    Column("received_at", BigInteger, nullable=False),
)

engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})


class ReceiptForm(BaseModel):
    model_config = ConfigDict(extra="allow")
    delivery_key: str = Field(min_length=1, max_length=64)
    run_id: int
    digest: str = Field(min_length=1, max_length=64)


def entry(row):
    return {
        "receipt": row["receipt"],
        "delivery_key": row["delivery_key"],
        "run_id": row["run_id"],
        "received_at": row["received_at"],
    }


@asynccontextmanager
async def lifespan(_app):
    if os.path.dirname(DB_PATH):
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    metadata.create_all(engine)
    yield


app = FastAPI(title="澄锚海图印务台·核收单接收", lifespan=lifespan)


@app.get("/health")
def health():
    with engine.connect() as db:
        db.execute(select(func.count()).select_from(intake))
    return {"status": "healthy", "drop_first": DROP_FIRST}


@app.post("/intake/receipts", status_code=201)
def receive(form: ReceiptForm, response: Response):
    now = int(time())
    document = form.model_dump_json()
    registered = None
    with engine.begin() as db:
        try:
            result = db.execute(insert(intake).values(
                delivery_key=form.delivery_key, run_id=form.run_id,
                document=document, received_at=now,
            ))
        except IntegrityError:
            pass  # 已登记过：下方按原回执返回，不重复登记
        else:
            receipt = f"PRT-{result.inserted_primary_key[0]:06d}"
            db.execute(intake.update().where(intake.c.id == result.inserted_primary_key[0])
                       .values(receipt=receipt))
            registered = receipt
    if registered is not None:
        if DROP_FIRST:
            # 故障注入：登记已落库但回执「丢失」，发行处只能凭重试拿到回执
            raise HTTPException(503, "回执丢失（故障注入），请重试")
        return {"receipt": registered, "delivery_key": form.delivery_key,
                "run_id": form.run_id, "received_at": now, "duplicate": False}
    with engine.connect() as db:
        row = db.execute(
            select(intake.c.receipt, intake.c.delivery_key, intake.c.run_id, intake.c.received_at)
            .where(intake.c.delivery_key == form.delivery_key)
        ).mappings().first()
    response.status_code = 200
    return {**entry(row), "duplicate": True}


@app.get("/intake/receipts")
def registered():
    with engine.connect() as db:
        rows = db.execute(
            select(intake.c.id, intake.c.delivery_key, intake.c.run_id,
                   intake.c.receipt, intake.c.received_at).order_by(intake.c.id)
        ).mappings()
        return [dict(row) for row in rows]
