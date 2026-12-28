from datetime import datetime

from sqlalchemy import (
    DateTime,
    Integer,
    String,
    UniqueConstraint,
    func
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base


class IdempotencyKey(Base):
    """Records a client-supplied Idempotency-Key and the resource it created.

    A new table (created automatically by create_all); no existing table is
    altered. The unique constraint makes concurrent duplicate requests safe.
    """

    __tablename__ = "idempotency_keys"

    __table_args__ = (
        UniqueConstraint("scope", "key", name="uq_idempotency_scope_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    # The operation the key applies to, e.g. "POST /api/trials".
    scope: Mapped[str] = mapped_column(String(100), nullable=False)

    key: Mapped[str] = mapped_column(String(255), nullable=False)

    # SHA-256 of the request body, to detect a key reused for a different request.
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    resource_id: Mapped[int] = mapped_column(Integer, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now()
    )
