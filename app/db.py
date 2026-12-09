"""Modelos e acesso ao banco. Na v1 as tabelas são criadas no startup.

Quando o schema mudar pela primeira vez, entra o Alembic (ver docs/decisoes.md).
"""

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Identity(Base):
    __tablename__ = "identities"
    __table_args__ = (UniqueConstraint("channel", "external_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel: Mapped[str] = mapped_column(String(50))
    external_id: Mapped[str] = mapped_column(String(200))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))


class ChatSession(Base):
    __tablename__ = "sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    channel: Mapped[str] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    # Conteúdo no formato da API, reenviado sem alterações nas próximas rodadas.
    content: Mapped[list[Any]] = mapped_column(JSON)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Action(Base):
    """Log de toda chamada de tool, com sucesso ou erro."""

    __tablename__ = "actions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    channel: Mapped[str] = mapped_column(String(50))
    domain: Mapped[str] = mapped_column(String(50))
    tool: Mapped[str] = mapped_column(String(200))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20))
    result: Mapped[str] = mapped_column(Text)
    duration_ms: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Agendamento(Base):
    """Lembrete, alarme ou ação da casa marcado para depois (app/agendador.py).

    O agendador nunca varre a tabela: guarda em memória a hora do próximo e só vai ao
    banco quando ela chega ou quando algo é criado ou cancelado. As consultas olham só
    os pendentes, por um índice parcial que contém apenas eles; os já feitos podem
    acumular sem deixar nada mais lento.
    """

    __tablename__ = "agendamentos"
    __table_args__ = (
        Index(
            "ix_agendamentos_pendentes",
            "quando",
            postgresql_where=text("status = 'pendente'"),
            sqlite_where=text("status = 'pendente'"),
        ),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Quem pediu (usuário do canal) e para quem é (nome no pessoal.yaml, se souber).
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    pessoa: Mapped[str | None] = mapped_column(String(100), nullable=True)
    canal: Mapped[str] = mapped_column(String(50))
    tipo: Mapped[str] = mapped_column(String(20))  # "lembrete" | "acao"
    # Lembrete: o recado. Ação: a instrução, que o assistente executa na hora.
    texto: Mapped[str] = mapped_column(Text)
    onde: Mapped[str] = mapped_column(String(20))  # "telegram" | "casa" | "ambos"
    quando: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Dias da semana para repetir (0 = segunda), vazio = uma vez só.
    repetir: Mapped[list[Any]] = mapped_column(JSON, default=list)
    # pendente -> executando -> feito | falhou | perdido; ou cancelado.
    status: Mapped[str] = mapped_column(String(20), default="pendente")
    resultado: Mapped[str | None] = mapped_column(Text, nullable=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    executado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Database:
    def __init__(self, url: str) -> None:
        self.engine: AsyncEngine = create_async_engine(url, pool_pre_ping=True)
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)

    async def create_all(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def seed_users(self, users: list[dict[str, Any]]) -> None:
        """Garante que os usuários e identidades do assistente.yaml existam."""
        async with self.sessionmaker() as db:
            for u in users or []:
                user = await db.scalar(select(User).where(User.name == u["name"]))
                if user is None:
                    user = User(name=u["name"])
                    db.add(user)
                    await db.flush()
                for ident in u.get("identities", []):
                    exists = await db.scalar(
                        select(Identity).where(
                            Identity.channel == ident["channel"],
                            Identity.external_id == str(ident["external_id"]),
                        )
                    )
                    if exists is None:
                        db.add(
                            Identity(
                                channel=ident["channel"],
                                external_id=str(ident["external_id"]),
                                user_id=user.id,
                            )
                        )
            await db.commit()

    async def ping(self) -> bool:
        from sqlalchemy import text

        try:
            async with self.engine.connect() as conn:
                await conn.execute(text("select 1"))
            return True
        except Exception:
            return False

    async def dispose(self) -> None:
        await self.engine.dispose()


async def resolve_user(db: AsyncSession, channel: str, external_id: str) -> int | None:
    ident = await db.scalar(
        select(Identity).where(Identity.channel == channel, Identity.external_id == external_id)
    )
    return ident.user_id if ident else None
