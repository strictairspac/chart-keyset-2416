from sqlalchemy import BigInteger, Column, ForeignKey, Integer, String, Table
from .base import metadata


deliveries = Table(
    "deliveries", metadata,
    Column("run_id", ForeignKey("runs.id"), primary_key=True),
    Column("status", String(16), nullable=False, index=True),
    Column("attempts", Integer, nullable=False),
    Column("receipt", String(64), nullable=True),
    Column("last_error", String(320), nullable=True),
    Column("next_retry", BigInteger, nullable=True),
    Column("created_at", BigInteger, nullable=False),
    Column("sent_at", BigInteger, nullable=True),
)
