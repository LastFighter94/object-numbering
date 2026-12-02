from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint, false
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Note(Base):
    """Preserve the legacy table in Alembic metadata for upgrades."""

    __tablename__ = "notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    author_id: Mapped[int] = mapped_column(Integer, nullable=False)
    author_name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class NumberingSettings(Base):
    __tablename__ = "numbering_settings"

    tenant: Mapped[str] = mapped_column(String(160), primary_key=True)
    scope: Mapped[str] = mapped_column(String(12))
    start_number: Mapped[int] = mapped_column(Integer)
    contract_format: Mapped[str] = mapped_column(String(12))


class RegistryObject(Base):
    __tablename__ = "numbering_objects"
    __table_args__ = (
        UniqueConstraint("tenant", "number", name="uq_numbering_object_number"),
        UniqueConstraint("tenant", "author_id", "request_id", name="uq_numbering_object_request"),
        UniqueConstraint("tenant", "id", name="uq_numbering_object_tenant_id"),
        Index("ix_numbering_object_proposal", "tenant", "status", "responsible_id", "number"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant: Mapped[str] = mapped_column(String(160))
    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    responsible_id: Mapped[int] = mapped_column(Integer)
    author_id: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(6))
    request_id: Mapped[str | None] = mapped_column(String(36))
    project_id: Mapped[str | None] = mapped_column(String(36))


class NumberingCode(Base):
    __tablename__ = "numbering_codes"
    __table_args__ = (UniqueConstraint("tenant", "kind", "code", name="uq_numbering_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(12))
    name: Mapped[str] = mapped_column(String(100))
    code: Mapped[str] = mapped_column(String(20))


class RegistryContract(Base):
    __tablename__ = "numbering_contracts"
    __table_args__ = (
        ForeignKeyConstraint(["tenant", "object_id"], ["numbering_objects.tenant", "numbering_objects.id"],
                             name="fk_numbering_contract_object"),
        UniqueConstraint("tenant", "author_id", "request_id", name="uq_numbering_contract_request"),
        Index("ix_numbering_contract_object", "tenant", "object_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant: Mapped[str] = mapped_column(String(160))
    object_id: Mapped[int] = mapped_column(Integer)
    author_id: Mapped[int] = mapped_column(Integer)
    request_id: Mapped[str] = mapped_column(String(36))
    title: Mapped[str] = mapped_column(String(200))
    number: Mapped[str] = mapped_column(String(64))


class NumberingSignature(Base):
    __tablename__ = "numbering_signature"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    secret: Mapped[str] = mapped_column(String(64))
