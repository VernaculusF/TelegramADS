"""Publication control service."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from telegram_ads.storage.repositories.system_setting import SystemSettingRepository


PUBLICATIONS_PAUSED_KEY = "publications_paused"


class PublicationControlService:
    """Control pause/resume state for publications."""

    def __init__(self) -> None:
        self._is_paused = False

    @property
    def is_paused(self) -> bool:
        """Return whether publications are paused."""

        return self._is_paused

    def pause(self) -> None:
        """Pause publications."""

        self._is_paused = True

    def resume(self) -> None:
        """Resume publications."""

        self._is_paused = False

    async def get_is_paused(self) -> bool:
        """Return pause state through the async handler-facing API."""

        return self.is_paused

    async def pause_publications(self) -> None:
        """Pause publications through the async handler-facing API."""

        self.pause()

    async def resume_publications(self) -> None:
        """Resume publications through the async handler-facing API."""

        self.resume()


class DatabasePublicationControlService(PublicationControlService):
    """Persist publication pause state in system settings."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        super().__init__()
        self._session_factory = session_factory

    async def get_is_paused(self) -> bool:
        async with self._session_factory() as session:
            repository = SystemSettingRepository(session)
            value = await repository.get_value(PUBLICATIONS_PAUSED_KEY)

        self._is_paused = _parse_bool(value)
        return self._is_paused

    async def pause_publications(self) -> None:
        await self._set_paused(True)

    async def resume_publications(self) -> None:
        await self._set_paused(False)

    async def _set_paused(self, is_paused: bool) -> None:
        async with self._session_factory() as session:
            repository = SystemSettingRepository(session)
            await repository.upsert(
                key=PUBLICATIONS_PAUSED_KEY,
                value="true" if is_paused else "false",
                description="Global publication pause flag.",
            )
            await session.commit()

        self._is_paused = is_paused


def _parse_bool(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on"}
