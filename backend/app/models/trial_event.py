from datetime import datetime

from sqlalchemy import (
    Integer,
    String,
    ForeignKey,
    Text,
    DateTime,
    UniqueConstraint,
    func
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base


class TrialEvent(Base):

    __tablename__ = "trial_events"

    __table_args__ = (
        UniqueConstraint(
            "trial_id",
            "sequence",
            name="uq_trial_event_sequence"
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        index=True
    )

    trial_id: Mapped[int] = mapped_column(
        ForeignKey("trials.id"),
        nullable=False,
        index=True
    )

    sequence: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )

    event_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False
    )

    payload: Mapped[str] = mapped_column(
        Text,
        nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now()
    )