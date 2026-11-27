from sqlalchemy import insert, literal, select

from src.constants.delivery_state import DeliveryState
from src.models import audit, cases, deliveries, reviews, runs, users  # Register the tables.
from src.models.base import metadata


def upgrade(connection):
    # Version 1 is additive and fully declarative.
    metadata.create_all(connection)
    # 历史已签核但尚未登记外发的单据补登推送任务（幂等，可随每次启动重放）
    backlog = select(
        reviews.reviews.c.run_id,
        literal(DeliveryState.PENDING.value),
        literal(0),
        reviews.reviews.c.created_at,
    ).where(~reviews.reviews.c.run_id.in_(select(deliveries.deliveries.c.run_id)))
    connection.execute(
        insert(deliveries.deliveries).from_select(
            ["run_id", "status", "attempts", "created_at"], backlog
        )
    )
