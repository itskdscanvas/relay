from datetime import datetime
from uuid import UUID, uuid7

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from relay.modules.identity.models import SessionRow, UserRow


class IdentityRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def commit(self) -> None:
        await self._session.commit()

    async def add_user(self, email: str, password_hash: str) -> UUID | None:
        """Create a user, or return None if the email is taken."""
        statement = (
            insert(UserRow)
            .values(id=uuid7(), email=email, password_hash=password_hash)
            .on_conflict_do_nothing(index_elements=[UserRow.email])
            .returning(UserRow.id)
        )
        return await self._session.scalar(statement)

    async def find_user(self, email: str) -> UserRow | None:
        return await self._session.scalar(select(UserRow).where(UserRow.email == email))

    async def set_password_hash(self, user_id: UUID, password_hash: str) -> None:
        await self._session.execute(
            update(UserRow).where(UserRow.id == user_id).values(password_hash=password_hash)
        )

    async def add_session(self, user_id: UUID, token_hash: bytes, expires_at: datetime) -> None:
        self._session.add(SessionRow(user_id=user_id, token_hash=token_hash, expires_at=expires_at))

    async def find_active_session(
        self, token_hash: bytes, now: datetime
    ) -> tuple[SessionRow, UserRow] | None:
        statement = (
            select(SessionRow, UserRow)
            .join(UserRow, UserRow.id == SessionRow.user_id)
            .where(
                SessionRow.token_hash == token_hash,
                SessionRow.revoked_at.is_(None),
                SessionRow.expires_at > now,
            )
        )
        row = (await self._session.execute(statement)).one_or_none()
        return (row[0], row[1]) if row else None

    async def revoke_session(self, token_hash: bytes, now: datetime) -> None:
        await self._session.execute(
            update(SessionRow)
            .where(SessionRow.token_hash == token_hash, SessionRow.revoked_at.is_(None))
            .values(revoked_at=now)
        )

    async def delete_expired_sessions(self, user_id: UUID, now: datetime) -> None:
        await self._session.execute(
            delete(SessionRow).where(SessionRow.user_id == user_id, SessionRow.expires_at <= now)
        )
