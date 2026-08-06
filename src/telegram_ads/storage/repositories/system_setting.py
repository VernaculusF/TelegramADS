"""System setting repository implementation."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_ads.storage.models import SystemSetting


class SystemSettingRepository:
    """CRUD operations for key-value system settings."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_all(self) -> list[SystemSetting]:
        result = await self._session.scalars(
            select(SystemSetting).order_by(SystemSetting.key.asc())
        )
        return list(result.all())

    async def get_value(self, key: str) -> str | None:
        setting = await self._session.scalar(select(SystemSetting).where(SystemSetting.key == key))
        if setting is None:
            return None
        return setting.value

    async def upsert(
        self,
        *,
        key: str,
        value: str,
        description: str | None = None,
    ) -> SystemSetting:
        setting = await self._session.scalar(
            select(SystemSetting).where(SystemSetting.key == key)
        )
        if setting is None:
            setting = SystemSetting(key=key, value=value, description=description)
            self._session.add(setting)
        else:
            setting.value = value
            setting.description = description

        await self._session.flush()
        return setting
