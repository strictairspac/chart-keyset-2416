from pydantic import BaseModel

from src.constants.delivery_state import DeliveryState


class DeliveryEntry(BaseModel):
    run_id: int
    status: DeliveryState
    attempts: int
    receipt: str | None
    last_error: str | None
    next_retry: int | None
    created_at: int
    sent_at: int | None
