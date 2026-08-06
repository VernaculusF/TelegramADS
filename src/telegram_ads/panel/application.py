"""FastAPI application factory for the web panel."""

from __future__ import annotations

import json
import logging
import re
from uuid import uuid4
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import AsyncIterator
from zoneinfo import ZoneInfo, available_timezones

from aiogram import Bot
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from telegram_ads.bot.telegram_gateway import TelegramGateway
from telegram_ads.config.settings import BOT_TOKEN_OVERRIDE_KEY, Settings
from telegram_ads.core.chat_connection import (
    TelegramChatConnectionError,
    TelegramChatIdentity,
    TelegramChatResolver,
)
from telegram_ads.core.message_removal import MessageRemovalService
from telegram_ads.core.message_removal_gateway import BotApiWithUserFallbackGateway
from telegram_ads.core.telegram_user_authorization import TelegramUserAuthorizationManager
from telegram_ads.storage.database import build_engine_from_settings, build_session_factory, init_models
from telegram_ads.storage.models import (
    Ad,
    Advertiser,
    Chat,
    PublicationLog,
    ScheduleEntry,
    SystemSetting,
)
from telegram_ads.storage.repositories.ad import AdRepository
from telegram_ads.storage.repositories.advertiser import AdvertiserRepository
from telegram_ads.storage.repositories.chat import ChatRepository
from telegram_ads.storage.repositories.publication_log import PublicationLogRepository
from telegram_ads.storage.repositories.schedule import ScheduleRepository
from telegram_ads.storage.repositories.system_setting import SystemSettingRepository


logger = logging.getLogger(__name__)

PANEL_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = PANEL_DIR / "templates"
STATIC_DIR = PANEL_DIR / "static"
DEFAULT_MEDIA_STORAGE_DIR = Path("data") / "media"


@dataclass(slots=True)
class DashboardSummary:
    active_chats: int = 0
    active_advertisers: int = 0
    active_ads: int = 0
    total_publications: int = 0
    published_publications: int = 0
    error_publications: int = 0
    deleted_publications: int = 0


@dataclass(slots=True)
class StatsRow:
    name: str
    total: int
    published: int
    errors: int
    deleted: int


@dataclass(slots=True)
class PublicationStats:
    summary: DashboardSummary
    by_advertiser: list[StatsRow]
    by_chat: list[StatsRow]
    by_ad: list[StatsRow]


def build_panel_app(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    message_removal_gateway: object | None = None,
    media_storage_dir: Path | str | None = None,
    telegram_chat_resolver: TelegramChatResolver | None = None,
) -> FastAPI:
    """Build the web panel application."""

    settings = Settings()
    media_storage_path = Path(media_storage_dir or settings.media_storage_dir)
    telegram_user_authorization = (
        TelegramUserAuthorizationManager(
            api_id=settings.telegram_api_id,
            api_hash=settings.telegram_api_hash,
            session_path=settings.telegram_user_session,
        )
        if settings.telegram_api_id and settings.telegram_api_hash
        else None
    )
    owned_engine = None

    if session_factory is None and _has_configured_database_url(settings):
        owned_engine = build_engine_from_settings(settings)
        session_factory = build_session_factory(owned_engine)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            if owned_engine is not None:
                await init_models(owned_engine)
            yield
        finally:
            if telegram_user_authorization is not None:
                await telegram_user_authorization.close()
            if owned_engine is not None:
                await owned_engine.dispose()

    app = FastAPI(
        title="TelegramADS Control",
        lifespan=lifespan if owned_engine is not None else None,
    )
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    media_storage_path.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.mount("/media", StaticFiles(directory=str(media_storage_path)), name="media")
    if owned_engine is not None:
        app.state.panel_owned_engine = owned_engine

    @app.exception_handler(HTTPException)
    async def panel_http_exception_handler(request: Request, exc: HTTPException) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "error.html",
            {
                "status_code": exc.status_code,
                "error_message": _humanize_error_detail(exc.detail),
                "back_url": request.headers.get("referer") or "/",
            },
            status_code=exc.status_code,
        )

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request) -> HTMLResponse:
        summary = await load_dashboard_summary(session_factory=session_factory)
        return templates.TemplateResponse(
            request,
            "dashboard.html",
            {
                "summary": summary,
                "sections": [
                    {"title": "Чаты", "description": "Telegram-группы для публикации рекламы.", "path": "/chats"},
                    {
                        "title": "Рекламодатели",
                        "description": "Клиенты, контакты и управление всей их рекламой.",
                        "path": "/advertisers",
                    },
                    {
                        "title": "Объявления",
                        "description": "Текст, ссылки, медиа и закрепление.",
                        "path": "/ads",
                    },
                    {
                        "title": "Расписание",
                        "description": "Слоты публикаций, повторы и статусы.",
                        "path": "/schedule",
                    },
                    {
                        "title": "Журнал",
                        "description": "История публикаций, ошибок и удалений.",
                        "path": "/publication-log",
                    },
                    {
                        "title": "Статистика",
                        "description": "Сводка по рекламодателям, чатам и объявлениям.",
                        "path": "/stats",
                    },
                    {
                        "title": "Настройки",
                        "description": "Часовой пояс, лимиты и планировщик.",
                        "path": "/settings",
                    },
                ]
            },
        )

    @app.get("/chats", response_class=HTMLResponse)
    async def chats(request: Request) -> HTMLResponse:
        chat_rows = await load_chat_rows(session_factory=session_factory)
        return templates.TemplateResponse(
            request,
            "chats.html",
            {"chats": chat_rows},
        )

    @app.post("/chats")
    async def create_chat(
        telegram_link: str = Form(...),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")

        identity = await _resolve_panel_telegram_chat(
            telegram_link=telegram_link,
            resolver=telegram_chat_resolver,
            session_factory=session_factory,
            settings=settings,
        )
        async with session_factory() as session:
            await ChatRepository(session).upsert_from_telegram(
                telegram_chat_id=identity.telegram_chat_id,
                title=identity.title,
                username=identity.username,
                invite_link=identity.public_link,
                is_active=True,
            )
            await session.commit()
        return RedirectResponse("/chats", status_code=303)

    @app.post("/chats/{chat_id}/toggle")
    async def toggle_chat(
        chat_id: int,
        is_active: str = Form(...),
        confirm: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)

        async with session_factory() as session:
            repository = ChatRepository(session)
            await repository.set_active(chat_id=chat_id, is_active=_parse_bool(is_active))
            await session.commit()
        return RedirectResponse("/chats", status_code=303)

    @app.post("/chats/{chat_id}/update")
    async def update_chat(
        chat_id: int,
        title: str = Form(...),
        telegram_link: str = Form(""),
        confirm: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)

        async with session_factory() as session:
            repository = ChatRepository(session)
            existing_chat = await repository.get_by_id(chat_id)
            if existing_chat is None:
                raise HTTPException(status_code=404, detail="Chat not found.")

        identity: TelegramChatIdentity | None = None
        if telegram_link.strip():
            identity = await _resolve_panel_telegram_chat(
                telegram_link=telegram_link,
                resolver=telegram_chat_resolver,
                session_factory=session_factory,
                settings=settings,
            )

        async with session_factory() as session:
            repository = ChatRepository(session)
            existing_chat = await repository.get_by_id(chat_id)
            if existing_chat is None:
                raise HTTPException(status_code=404, detail="Chat not found.")
            if identity is not None:
                duplicate = await repository.get_by_telegram_chat_id(
                    identity.telegram_chat_id
                )
                if duplicate is not None and duplicate.id != chat_id:
                    raise HTTPException(
                        status_code=400,
                        detail="Этот Telegram-чат уже подключён к CRM.",
                    )
            chat = await repository.update(
                chat_id=chat_id,
                title=_require_non_empty(title, "title"),
                username=identity.username if identity else existing_chat.username,
                invite_link=identity.public_link if identity else existing_chat.invite_link,
                telegram_chat_id=(
                    identity.telegram_chat_id if identity else existing_chat.telegram_chat_id
                ),
            )
            if chat is None:
                raise HTTPException(status_code=404, detail="Chat not found.")
            await session.commit()
        return RedirectResponse("/chats", status_code=303)

    @app.post("/chats/{chat_id}/delete")
    async def delete_chat(
        chat_id: int,
        confirm: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)

        async with session_factory() as session:
            repository = ChatRepository(session)
            deleted = await repository.delete(chat_id)
            if not deleted:
                raise HTTPException(status_code=404, detail="Chat not found.")
            await session.commit()
        return RedirectResponse("/chats", status_code=303)

    @app.get("/advertisers", response_class=HTMLResponse)
    async def advertisers(request: Request, q: str = "") -> HTMLResponse:
        app_timezone = await load_system_setting_value(
            session_factory=session_factory,
            key="default_timezone",
            default=settings.app_timezone,
        )
        search_query = q.strip()
        advertiser_rows = await load_advertiser_rows(
            session_factory=session_factory,
            search_query=search_query,
        )
        chat_rows = await load_chat_rows(session_factory=session_factory)
        return templates.TemplateResponse(
            request,
            "advertisers.html",
            {
                "advertisers": advertiser_rows,
                "chats": chat_rows,
                "search_query": search_query,
                "removed_count": request.query_params.get("removed"),
                "failed_count": request.query_params.get("failed"),
                "now_local_input": datetime.now(ZoneInfo(app_timezone)).strftime("%Y-%m-%dT%H:%M"),
                "format_panel_datetime_input": lambda value: _format_panel_datetime_input(
                    value,
                    timezone_name=app_timezone,
                ),
            },
        )

    @app.post("/advertisers")
    async def create_advertiser(
        name: str = Form(...),
        telegram_username: str = Form(""),
        phone: str = Form(""),
        email: str = Form(""),
        comment: str = Form(""),
        advertising_end_date: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")

        async with session_factory() as session:
            repository = AdvertiserRepository(session)
            await repository.create(
                name=_require_non_empty(name, "name"),
                telegram_username=_clean_optional_string(telegram_username),
                phone=_clean_optional_string(phone),
                email=_clean_optional_string(email),
                comment=_clean_optional_string(comment),
                advertising_end_date=_parse_advertiser_end_date(advertising_end_date),
            )
            await session.commit()
        return RedirectResponse("/advertisers", status_code=303)

    @app.post("/advertisers/{advertiser_id}/update")
    async def update_advertiser(
        advertiser_id: int,
        name: str = Form(...),
        telegram_username: str = Form(""),
        phone: str = Form(""),
        email: str = Form(""),
        comment: str = Form(""),
        advertising_end_date: str = Form(""),
        confirm: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)

        async with session_factory() as session:
            repository = AdvertiserRepository(session)
            advertiser = await repository.update(
                advertiser_id=advertiser_id,
                name=_require_non_empty(name, "name"),
                telegram_username=_clean_optional_string(telegram_username),
                phone=_clean_optional_string(phone),
                email=_clean_optional_string(email),
                comment=_clean_optional_string(comment),
                advertising_end_date=_parse_advertiser_end_date(advertising_end_date),
            )
            if advertiser is None:
                raise HTTPException(status_code=404, detail="Advertiser not found.")
            await session.commit()
        return RedirectResponse("/advertisers", status_code=303)

    @app.post("/advertisers/{advertiser_id}/remove-messages")
    async def remove_advertiser_messages(
        advertiser_id: int,
        chat_id: str = Form(""),
        confirm: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)

        bot: Bot | None = None
        gateway = message_removal_gateway
        if gateway is None:
            bot_token = await load_bot_token(
                session_factory=session_factory,
                settings=settings,
            )
            if not bot_token:
                raise HTTPException(status_code=400, detail="BOT_TOKEN is required for deletion.")
            bot = Bot(token=bot_token)
            gateway = TelegramGateway(bot)
            if telegram_user_authorization is not None:
                await telegram_user_authorization.refresh()
                if telegram_user_authorization.status == "authorized":
                    gateway = BotApiWithUserFallbackGateway(
                        primary=gateway,
                        fallback=telegram_user_authorization,
                    )

        try:
            async with session_factory() as session:
                result = await MessageRemovalService(
                    session=session,
                    gateway=gateway,
                ).remove_advertiser_messages(
                    advertiser_id=advertiser_id,
                    chat_id=_clean_optional_int(chat_id),
                )
                await session.commit()
        finally:
            if bot is not None:
                await bot.session.close()

        return RedirectResponse(
            f"/advertisers?removed={result.deleted_count}&failed={result.failed_count}",
            status_code=303,
        )

    @app.post("/advertisers/{advertiser_id}/delete")
    async def delete_advertiser(
        advertiser_id: int,
        confirm: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)

        stored_media_values: list[str] = []
        async with session_factory() as session:
            repository = AdvertiserRepository(session)
            stored_media_values = [
                value
                for value in (
                    await session.scalars(
                        select(Ad.media_path).where(Ad.advertiser_id == advertiser_id)
                    )
                ).all()
                if value
            ]
            deleted = await repository.delete_crm_data(advertiser_id)
            if not deleted:
                raise HTTPException(status_code=404, detail="Advertiser not found.")
            await session.commit()
        _delete_local_media_files(
            media_storage_dir=media_storage_path,
            stored_media_values=stored_media_values,
        )
        return RedirectResponse("/advertisers", status_code=303)

    @app.post("/advertisers/{advertiser_id}/toggle")
    async def toggle_advertiser(
        advertiser_id: int,
        is_active: str = Form(...),
        confirm: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)

        async with session_factory() as session:
            repository = AdvertiserRepository(session)
            await repository.set_active(
                advertiser_id=advertiser_id,
                is_active=_parse_bool(is_active),
            )
            await session.commit()
        return RedirectResponse("/advertisers", status_code=303)

    @app.get("/ads", response_class=HTMLResponse)
    async def ads(
        request: Request,
        advertiser_id: str = "",
        chat_id: str = "",
        status: str = "",
        media_type: str = "",
        q: str = "",
    ) -> HTMLResponse:
        app_timezone = await load_system_setting_value(
            session_factory=session_factory,
            key="default_timezone",
            default=settings.app_timezone,
        )
        search_query = q.strip()
        selected_advertiser_id = _clean_optional_int(advertiser_id)
        selected_chat_id = _clean_optional_int(chat_id)
        selected_status = _validate_optional_filter(status, {"active", "inactive", "archived"})
        selected_media_type = _validate_optional_filter(
            media_type,
            {"text", "photo", "video", "document", "audio", "album"},
        )
        ad_rows = await load_ad_rows(
            session_factory=session_factory,
            advertiser_id=selected_advertiser_id,
            chat_id=selected_chat_id,
            status=selected_status,
            media_type=selected_media_type,
            search_query=search_query,
            include_archived=selected_status == "archived",
        )
        advertiser_rows = await load_advertiser_rows(session_factory=session_factory)
        chat_rows = await load_chat_rows(session_factory=session_factory)
        return templates.TemplateResponse(
            request,
            "ads.html",
            {
                "ads": ad_rows,
                "advertisers": [advertiser for advertiser in advertiser_rows if advertiser.is_active],
                "all_advertisers": advertiser_rows,
                "chats": [chat for chat in chat_rows if chat.is_active],
                "all_chats": chat_rows,
                "selected_advertiser_id": selected_advertiser_id,
                "selected_chat_id": selected_chat_id,
                "selected_status": selected_status or "",
                "selected_media_type": selected_media_type or "",
                "search_query": search_query,
                "media_types": ["text", "photo", "video", "document", "audio", "album"],
                "timezone_label": _format_timezone_label(app_timezone),
                "now_local_input": datetime.now(ZoneInfo(app_timezone)).strftime("%Y-%m-%dT%H:%M"),
            },
        )

    @app.post("/ads")
    async def create_ad(
        advertiser_id: str = Form(...),
        title: str = Form(""),
        text: str = Form(...),
        media_type: str = Form("text"),
        media_path: str = Form(""),
        media_upload: list[UploadFile] | None = File(None),
        chat_ids: list[str] | None = Form(None),
        location_type: str = Form(""),
        location_value: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")

        async with session_factory() as session:
            repository = AdRepository(session)
            uploaded_media = await _store_media_uploads(
                media_storage_dir=media_storage_path,
                uploads=media_upload,
            )
            resolved_media_type = _resolve_media_type(
                media_type=media_type,
                media_path=media_path,
                uploaded_media=uploaded_media,
            )
            parsed_advertiser_id = _parse_required_int(advertiser_id, "advertiser_id")
            parsed_chat_ids = _clean_int_list(chat_ids or [])
            if chat_ids is not None and parsed_chat_ids:
                active_chat_count = await session.scalar(
                    select(func.count(Chat.id)).where(
                        Chat.id.in_(parsed_chat_ids),
                        Chat.is_active.is_(True),
                    )
                )
                if active_chat_count != len(parsed_chat_ids):
                    raise HTTPException(status_code=400, detail="One or more selected chats are unavailable.")
            await repository.create(
                advertiser_id=parsed_advertiser_id,
                title=_clean_optional_string(title),
                text=_require_non_empty(text, "text"),
                media_type=resolved_media_type,
                media_path=_normalize_media_path(
                    media_type=resolved_media_type,
                    media_path=media_path,
                    uploaded_media=uploaded_media,
                ),
                location_type=_validate_location_type(location_type),
                location_value=_validate_location_value(location_type, location_value),
                chat_ids=parsed_chat_ids,
            )
            await session.commit()
        return RedirectResponse("/ads", status_code=303)

    @app.post("/ads/{ad_id}/update")
    async def update_ad(
        ad_id: int,
        advertiser_id: str = Form(...),
        title: str = Form(""),
        text: str = Form(...),
        media_type: str = Form("text"),
        media_path: str = Form(""),
        media_upload: list[UploadFile] | None = File(None),
        chat_ids: list[str] | None = Form(None),
        location_type: str = Form(""),
        location_value: str = Form(""),
        confirm: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)

        async with session_factory() as session:
            repository = AdRepository(session)
            existing_ad = await repository.get_by_id(ad_id)
            if existing_ad is None:
                raise HTTPException(status_code=404, detail="Ad not found.")

            uploaded_media = await _store_media_uploads(
                media_storage_dir=media_storage_path,
                uploads=media_upload,
            )
            if uploaded_media or _clean_optional_string(media_path) is not None:
                resolved_media_type = _resolve_media_type(
                    media_type=media_type,
                    media_path=media_path,
                    uploaded_media=uploaded_media,
                )
                normalized_media_path = _normalize_media_path(
                    media_type=resolved_media_type,
                    media_path=media_path,
                    uploaded_media=uploaded_media,
                )
            else:
                resolved_media_type = existing_ad.media_type
                normalized_media_path = existing_ad.media_path

            parsed_advertiser_id = _parse_required_int(advertiser_id, "advertiser_id")
            parsed_chat_ids = _clean_int_list(chat_ids or [])
            if chat_ids is not None and parsed_chat_ids:
                active_chat_count = await session.scalar(
                    select(func.count(Chat.id)).where(
                        Chat.id.in_(parsed_chat_ids),
                        Chat.is_active.is_(True),
                    )
                )
                if active_chat_count != len(parsed_chat_ids):
                    raise HTTPException(status_code=400, detail="One or more selected chats are unavailable.")
            await repository.update(
                ad_id=ad_id,
                advertiser_id=parsed_advertiser_id,
                title=_clean_optional_string(title),
                text=_require_non_empty(text, "text"),
                media_type=resolved_media_type,
                media_path=normalized_media_path,
                location_type=_validate_location_type(location_type),
                location_value=_validate_location_value(location_type, location_value),
                chat_ids=parsed_chat_ids if chat_ids is not None else None,
            )
            await session.commit()
        return RedirectResponse("/ads", status_code=303)

    @app.post("/ads/{ad_id}/toggle")
    async def toggle_ad(
        ad_id: int,
        is_active: str = Form(...),
        confirm: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)

        async with session_factory() as session:
            repository = AdRepository(session)
            await repository.set_active(ad_id=ad_id, is_active=_parse_bool(is_active))
            await session.commit()
        return RedirectResponse("/ads", status_code=303)

    @app.post("/ads/{ad_id}/duplicate")
    async def duplicate_ad(
        ad_id: int,
        confirm: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)

        async with session_factory() as session:
            repository = AdRepository(session)
            duplicated = await repository.duplicate(ad_id)
            if duplicated is None:
                raise HTTPException(status_code=404, detail="Ad not found.")
            await session.commit()
        return RedirectResponse("/ads", status_code=303)

    @app.post("/ads/{ad_id}/archive")
    async def archive_ad(
        ad_id: int,
        confirm: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)

        async with session_factory() as session:
            repository = AdRepository(session)
            archived = await repository.archive(ad_id)
            if archived is None:
                raise HTTPException(status_code=404, detail="Ad not found.")
            await session.commit()
        return RedirectResponse("/ads", status_code=303)

    @app.get("/schedule", response_class=HTMLResponse)
    async def schedule(request: Request, week: str = "") -> HTMLResponse:
        app_timezone = await load_system_setting_value(
            session_factory=session_factory,
            key="default_timezone",
            default=settings.app_timezone,
        )
        schedule_rows = await load_schedule_rows(session_factory=session_factory)
        ad_rows = await load_ad_rows(session_factory=session_factory)
        chat_rows = await load_chat_rows(session_factory=session_factory)
        calendar_week_start = _parse_calendar_week_start(
            week,
            timezone_name=app_timezone,
        )
        calendar_days = _build_schedule_calendar(
            entries=schedule_rows,
            week_start=calendar_week_start,
            timezone_name=app_timezone,
        )
        return templates.TemplateResponse(
            request,
            "schedule.html",
            {
                "schedule_entries": schedule_rows,
                "ads": [ad for ad in ad_rows if ad.is_active],
                "chats": [chat for chat in chat_rows if chat.is_active],
                "timezone": app_timezone,
                "timezone_label": _format_timezone_label(app_timezone),
                "calendar_days": calendar_days,
                "calendar_week_start": calendar_week_start.isoformat(),
                "calendar_week_title": _format_calendar_week_title(calendar_week_start),
                "calendar_previous_week": (calendar_week_start - timedelta(days=7)).isoformat(),
                "calendar_next_week": (calendar_week_start + timedelta(days=7)).isoformat(),
                "calendar_current_week": _current_week_start(app_timezone).isoformat(),
                "calendar_slot_count": sum(len(day["items"]) for day in calendar_days),
                "now_local_input": datetime.now(ZoneInfo(app_timezone)).strftime("%Y-%m-%dT%H:%M"),
                "format_recurrence_rule": _format_recurrence_rule,
                "recurrence_kind": _recurrence_kind,
                "recurrence_interval": _recurrence_interval,
                "format_panel_datetime": lambda value: _format_panel_datetime(
                    value,
                    timezone_name=app_timezone,
                ),
                "format_panel_datetime_input": lambda value: _format_panel_datetime_input(
                    value,
                    timezone_name=app_timezone,
                ),
                "format_panel_end_date_input": lambda value: _format_panel_end_date_input(
                    value,
                    timezone_name=app_timezone,
                ),
            },
        )

    @app.post("/schedule")
    async def create_schedule_entry(
        ad_id: str = Form(...),
        chat_id: str = Form(""),
        chat_ids: list[str] | None = Form(None),
        scheduled_at: str = Form(""),
        schedule_date: str = Form(""),
        schedule_time: str = Form("12:00"),
        end_date: str = Form(""),
        recurrence_rule: str = Form(""),
        recurrence_kind: str = Form("days"),
        recurrence_interval: str = Form("1"),
        recurrence_mode: str = Form(""),
        pin_enabled: str = Form("false"),
        return_week: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")

        app_timezone = await load_system_setting_value(
            session_factory=session_factory,
            key="default_timezone",
            default=settings.app_timezone,
        )
        parsed_scheduled_at = _parse_schedule_form_datetime(
            scheduled_at=scheduled_at,
            schedule_date=schedule_date,
            schedule_time=schedule_time,
            timezone_name=app_timezone,
        )
        parsed_ends_at = _parse_schedule_end_date(
            end_date,
            timezone_name=app_timezone,
        )
        _validate_schedule_window(parsed_scheduled_at, parsed_ends_at)
        parsed_ad_id = _parse_required_int(ad_id, "ad_id")
        parsed_chat_ids = _clean_int_list(chat_ids or ([chat_id] if chat_id.strip() else []))
        if not parsed_chat_ids:
            raise HTTPException(status_code=400, detail="Select at least one chat.")
        async with session_factory() as session:
            ad = await session.get(Ad, parsed_ad_id)
            if ad is None or not ad.is_active or ad.is_archived:
                raise HTTPException(status_code=400, detail="Выбранное объявление недоступно.")
            chats = list((await session.scalars(select(Chat).where(Chat.id.in_(parsed_chat_ids)))).all())
            if len(chats) != len(parsed_chat_ids) or any(not chat.is_active for chat in chats):
                raise HTTPException(status_code=400, detail="One or more selected chats are unavailable.")
            repository = ScheduleRepository(session)
            resolved_recurrence = _resolve_schedule_recurrence(
                recurrence_mode=recurrence_mode,
                recurrence_kind=recurrence_kind,
                recurrence_interval=recurrence_interval,
                legacy_rule=recurrence_rule,
            )
            for parsed_chat_id in parsed_chat_ids:
                await repository.create(
                    ad_id=parsed_ad_id,
                    chat_id=parsed_chat_id,
                    scheduled_at=parsed_scheduled_at,
                    recurrence_rule=resolved_recurrence,
                    ends_at=parsed_ends_at,
                    pin_enabled=_parse_bool(pin_enabled),
                )
            await session.commit()
        return RedirectResponse(_schedule_redirect_url(return_week), status_code=303)

    @app.post("/schedule/auto-distribute")
    async def auto_distribute_schedule(
        ad_ids: list[str] | None = Form(None),
        chat_id: str = Form(""),
        chat_ids: list[str] | None = Form(None),
        publications_per_ad: str = Form("1"),
        week_start: str = Form(""),
        start_time: str = Form("10:00"),
        end_time: str = Form("20:00"),
        end_date: str = Form(""),
        recurrence_mode: str = Form("weekly"),
        return_week: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")

        app_timezone = await load_system_setting_value(
            session_factory=session_factory,
            key="default_timezone",
            default=settings.app_timezone,
        )
        cleaned_ad_ids = _clean_int_list(ad_ids or [])
        if not cleaned_ad_ids:
            raise HTTPException(status_code=400, detail="Select at least one ad.")
        parsed_chat_ids = _clean_int_list(chat_ids or ([chat_id] if chat_id.strip() else []))
        if not parsed_chat_ids:
            raise HTTPException(status_code=400, detail="Select at least one chat.")
        frequency = _parse_required_int(publications_per_ad, "publications_per_ad")
        if frequency < 1 or frequency > 7:
            raise HTTPException(
                status_code=400,
                detail="publications_per_ad must be between 1 and 7.",
            )
        selected_week = _parse_calendar_week_start(
            week_start or return_week,
            timezone_name=app_timezone,
        )
        if recurrence_mode not in {"weekly", "once"}:
            raise HTTPException(status_code=400, detail="Неизвестный режим повтора.")
        parsed_ends_at = _parse_schedule_end_date(
            end_date,
            timezone_name=app_timezone,
        )
        slots = _build_auto_distribution_slots(
            ad_ids=cleaned_ad_ids,
            week_start=selected_week,
            publications_per_ad=frequency,
            start_time=_parse_clock_time(start_time, "start_time"),
            end_time=_parse_clock_time(end_time, "end_time"),
            timezone_name=app_timezone,
        )
        if parsed_ends_at is not None:
            for _, slot_at in slots:
                _validate_schedule_window(slot_at, parsed_ends_at)

        async with session_factory() as session:
            valid_ads = set(
                (
                    await session.scalars(
                        select(Ad.id).where(
                            Ad.id.in_(cleaned_ad_ids),
                            Ad.is_active.is_(True),
                            Ad.is_archived.is_(False),
                        )
                    )
                ).all()
            )
            if valid_ads != set(cleaned_ad_ids):
                raise HTTPException(status_code=400, detail="One or more ads are unavailable.")
            chats = list((await session.scalars(select(Chat).where(Chat.id.in_(parsed_chat_ids)))).all())
            if len(chats) != len(parsed_chat_ids) or any(not chat.is_active for chat in chats):
                raise HTTPException(status_code=400, detail="One or more selected chats are unavailable.")

            repository = ScheduleRepository(session)
            recurrence = "weekly" if recurrence_mode == "weekly" else None
            for parsed_chat_id in parsed_chat_ids:
                for ad_id_value, scheduled_datetime in slots:
                    await repository.create(
                        ad_id=ad_id_value,
                        chat_id=parsed_chat_id,
                        scheduled_at=scheduled_datetime,
                        recurrence_rule=recurrence,
                        ends_at=parsed_ends_at,
                        pin_enabled=False,
                        update_existing=False,
                    )
            await session.commit()
        return RedirectResponse(_schedule_redirect_url(selected_week.isoformat()), status_code=303)

    @app.post("/schedule/{entry_id}/status")
    async def update_schedule_status(
        entry_id: int,
        status: str = Form(...),
        confirm: str = Form(""),
        return_week: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)

        async with session_factory() as session:
            repository = ScheduleRepository(session)
            entry = await session.get(ScheduleEntry, entry_id)
            _ensure_manual_schedule_entry(entry)
            await repository.set_status(entry_id=entry_id, status=_validate_schedule_status(status))
            await session.commit()
        return RedirectResponse(_schedule_redirect_url(return_week), status_code=303)

    @app.post("/schedule/{entry_id}/update")
    async def update_schedule_entry(
        entry_id: int,
        ad_id: str = Form(...),
        chat_id: str = Form(...),
        scheduled_at: str = Form(...),
        recurrence_rule: str = Form(""),
        recurrence_kind: str = Form("days"),
        recurrence_interval: str = Form("1"),
        recurrence_mode: str = Form(""),
        end_date: str = Form(""),
        pin_enabled: str = Form("false"),
        status: str = Form("scheduled"),
        confirm: str = Form(""),
        return_week: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)

        app_timezone = await load_system_setting_value(
            session_factory=session_factory,
            key="default_timezone",
            default=settings.app_timezone,
        )
        parsed_scheduled_at = _parse_panel_datetime_or_now(
            scheduled_at,
            timezone_name=app_timezone,
        )
        parsed_ends_at = _parse_schedule_end_date(
            end_date,
            timezone_name=app_timezone,
        )
        _validate_schedule_window(parsed_scheduled_at, parsed_ends_at)
        parsed_ad_id = _parse_required_int(ad_id, "ad_id")
        parsed_chat_id = _parse_required_int(chat_id, "chat_id")
        async with session_factory() as session:
            repository = ScheduleRepository(session)
            existing_entry = await session.get(ScheduleEntry, entry_id)
            _ensure_manual_schedule_entry(existing_entry)
            ad = await session.get(Ad, parsed_ad_id)
            chat = await session.get(Chat, parsed_chat_id)
            if ad is None or not ad.is_active or ad.is_archived:
                raise HTTPException(status_code=400, detail="Выбранное объявление недоступно.")
            if chat is None or not chat.is_active:
                raise HTTPException(status_code=400, detail="Выбранный чат недоступен.")
            entry = await repository.update(
                entry_id=entry_id,
                ad_id=parsed_ad_id,
                chat_id=parsed_chat_id,
                scheduled_at=parsed_scheduled_at,
                recurrence_rule=_resolve_schedule_recurrence(
                    recurrence_mode=recurrence_mode,
                    recurrence_kind=recurrence_kind,
                    recurrence_interval=recurrence_interval,
                    legacy_rule=recurrence_rule,
                ),
                ends_at=parsed_ends_at,
                pin_enabled=_parse_bool(pin_enabled),
                status=_validate_schedule_status(status),
            )
            if entry is None:
                raise HTTPException(status_code=404, detail="Schedule entry not found.")
            await session.commit()
        return RedirectResponse(_schedule_redirect_url(return_week), status_code=303)

    @app.post("/schedule/{entry_id}/delete")
    async def delete_schedule_entry(
        entry_id: int,
        confirm: str = Form(""),
        return_week: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)

        async with session_factory() as session:
            repository = ScheduleRepository(session)
            entry = await session.get(ScheduleEntry, entry_id)
            _ensure_manual_schedule_entry(entry)
            deleted = await repository.delete(entry_id)
            if not deleted:
                raise HTTPException(status_code=404, detail="Schedule entry not found.")
            await session.commit()
        return RedirectResponse(_schedule_redirect_url(return_week), status_code=303)

    @app.get("/publication-log", response_class=HTMLResponse)
    async def publication_log(
        request: Request,
        status: str = "",
        advertiser_id: str = "",
        chat_id: str = "",
        date_from: str = "",
        date_to: str = "",
    ) -> HTMLResponse:
        app_timezone = await load_system_setting_value(
            session_factory=session_factory,
            key="default_timezone",
            default=settings.app_timezone,
        )
        selected_status = _validate_optional_filter(status, {"published", "error", "deleted"})
        selected_advertiser_id = _clean_optional_int(advertiser_id)
        selected_chat_id = _clean_optional_int(chat_id)
        selected_date_from = _parse_optional_date(date_from, timezone_name=app_timezone)
        selected_date_to = _parse_optional_date(
            date_to,
            timezone_name=app_timezone,
            end_of_day=True,
        )
        log_rows = await load_publication_log_rows(
            session_factory=session_factory,
            status=selected_status,
            advertiser_id=selected_advertiser_id,
            chat_id=selected_chat_id,
            date_from=selected_date_from,
            date_to=selected_date_to,
        )
        advertiser_rows = await load_advertiser_rows(session_factory=session_factory)
        chat_rows = await load_chat_rows(session_factory=session_factory)
        return templates.TemplateResponse(
            request,
            "publication_log.html",
            {
                "logs": log_rows,
                "selected_status": selected_status or "",
                "selected_advertiser_id": selected_advertiser_id,
                "selected_chat_id": selected_chat_id,
                "selected_date_from": date_from,
                "selected_date_to": date_to,
                "advertisers": advertiser_rows,
                "chats": chat_rows,
                "statuses": ["published", "error", "deleted"],
                "timezone_label": _format_timezone_label(app_timezone),
                "format_panel_datetime": lambda value: _format_panel_datetime(
                    value,
                    timezone_name=app_timezone,
                ),
            },
        )

    @app.get("/stats", response_class=HTMLResponse)
    async def stats(request: Request) -> HTMLResponse:
        publication_stats = await load_publication_stats(session_factory=session_factory)
        return templates.TemplateResponse(
            request,
            "stats.html",
            {"stats": publication_stats},
        )

    @app.post("/stats/reset")
    async def reset_stats(confirm: str = Form("")) -> RedirectResponse:
        """Clear CRM publication history without touching Telegram messages or schedules."""

        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")
        _require_confirm(confirm)
        async with session_factory() as session:
            await session.execute(delete(PublicationLog))
            await session.commit()
        return RedirectResponse("/stats?reset=1", status_code=303)

    @app.get("/settings", response_class=HTMLResponse)
    async def system_settings(request: Request) -> HTMLResponse:
        if telegram_user_authorization is not None:
            await telegram_user_authorization.refresh()
        app_timezone = await load_system_setting_value(
            session_factory=session_factory,
            key="default_timezone",
            default=settings.app_timezone,
        )
        bot_token = await load_bot_token(
            session_factory=session_factory,
            settings=settings,
        )
        setting_rows = await load_system_setting_rows(session_factory=session_factory)
        stored_setting_values = {row.key: row.value for row in setting_rows}
        return templates.TemplateResponse(
            request,
            "settings.html",
            {
                "settings": setting_rows,
                "bot_token_configured": bool(bot_token),
                "telegram_authorization_configured": telegram_user_authorization is not None,
                "telegram_authorization_status": (
                    telegram_user_authorization.status
                    if telegram_user_authorization is not None
                    else "not_configured"
                ),
                "telegram_authorization_qr": (
                    telegram_user_authorization.qr_data_url
                    if telegram_user_authorization is not None
                    else None
                ),
                "telegram_authorization_account": (
                    telegram_user_authorization.account_label
                    if telegram_user_authorization is not None
                    else None
                ),
                "telegram_authorization_error": (
                    telegram_user_authorization.error
                    if telegram_user_authorization is not None
                    else None
                ),
                "timezone_options": _timezone_options(),
                "default_settings": [
                    {
                        "key": "default_timezone",
                        "value": app_timezone,
                        "description": "Часовой пояс для расписания публикаций.",
                    },
                    {
                        "key": "scheduler_poll_seconds",
                        "value": stored_setting_values.get(
                            "scheduler_poll_seconds",
                            str(settings.scheduler_poll_seconds),
                        ),
                        "description": "Интервал проверки расписания в секундах.",
                    },
                    {
                        "key": "minimum_interval_minutes",
                        "value": stored_setting_values.get(
                            "minimum_interval_minutes",
                            "60",
                        ),
                        "description": "Минимальная пауза между публикациями в одном чате.",
                    },
                    {
                        "key": "advertiser_weekly_limit",
                        "value": stored_setting_values.get("advertiser_weekly_limit", "3"),
                        "description": "Лимит публикаций рекламодателя в неделю по умолчанию.",
                    },
                    {
                        "key": "schedule_max_retry_count",
                        "value": stored_setting_values.get("schedule_max_retry_count", "3"),
                        "description": "Максимум попыток публикации перед ошибкой слота.",
                    },
                ],
            },
        )

    @app.post("/settings")
    async def update_system_setting(
        key: str = Form(...),
        value: str = Form(""),
        description: str = Form(""),
    ) -> RedirectResponse:
        if session_factory is None:
            raise RuntimeError("Panel session factory is not configured.")

        async with session_factory() as session:
            repository = SystemSettingRepository(session)
            cleaned_key = _require_non_empty(key, "key")
            if cleaned_key == BOT_TOKEN_OVERRIDE_KEY:
                cleaned_value = value.strip()
                if not cleaned_value:
                    return RedirectResponse("/settings", status_code=303)
                _validate_bot_token(cleaned_value)
                await repository.upsert(
                    key=BOT_TOKEN_OVERRIDE_KEY,
                    value=cleaned_value,
                    description=_clean_optional_string(description)
                    or "Telegram BotFather token.",
                )
                await session.commit()
                return RedirectResponse("/settings", status_code=303)

            await repository.upsert(
                key=cleaned_key,
                value=_require_non_empty(value, "value"),
                description=_clean_optional_string(description),
            )
            await session.commit()
        return RedirectResponse("/settings", status_code=303)

    @app.post("/settings/telegram-authorization/start")
    async def start_telegram_user_authorization() -> RedirectResponse:
        if telegram_user_authorization is None:
            raise HTTPException(status_code=400, detail="Telegram API credentials are not configured.")
        await telegram_user_authorization.start()
        return RedirectResponse("/settings", status_code=303)

    @app.get("/settings/telegram-authorization/start")
    async def redirect_telegram_user_authorization_start() -> RedirectResponse:
        return RedirectResponse("/settings", status_code=303)

    @app.post("/settings/telegram-authorization/password")
    async def finish_telegram_user_authorization(
        password: str = Form(...),
    ) -> RedirectResponse:
        if telegram_user_authorization is None:
            raise HTTPException(status_code=400, detail="Telegram API credentials are not configured.")
        await telegram_user_authorization.submit_password(password)
        return RedirectResponse("/settings", status_code=303)

    @app.post("/settings/telegram-authorization/disconnect")
    async def disconnect_telegram_user_authorization(
        confirm: str = Form(""),
    ) -> RedirectResponse:
        if telegram_user_authorization is None:
            raise HTTPException(status_code=400, detail="Telegram API credentials are not configured.")
        _require_confirm(confirm)
        await telegram_user_authorization.disconnect_account()
        return RedirectResponse("/settings", status_code=303)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


async def load_dashboard_summary(
    *,
    session_factory: async_sessionmaker[AsyncSession] | None,
) -> DashboardSummary:
    """Load dashboard counters from storage."""

    if session_factory is None:
        return DashboardSummary()

    async with session_factory() as session:
        log_summary = await PublicationLogRepository(session).get_summary()
        active_chats = await _count_active_chats(session)
        active_advertisers = await _count_active_advertisers(session)
        active_ads = await _count_active_ads(session)

    return DashboardSummary(
        active_chats=active_chats,
        active_advertisers=active_advertisers,
        active_ads=active_ads,
        total_publications=log_summary.total,
        published_publications=log_summary.published,
        error_publications=log_summary.errors,
        deleted_publications=log_summary.deleted,
    )


async def load_chat_rows(
    *,
    session_factory: async_sessionmaker[AsyncSession] | None,
) -> list[Chat]:
    if session_factory is None:
        return []

    async with session_factory() as session:
        return await ChatRepository(session).list_all()


async def load_advertiser_rows(
    *,
    session_factory: async_sessionmaker[AsyncSession] | None,
    search_query: str = "",
) -> list[Advertiser]:
    if session_factory is None:
        return []

    async with session_factory() as session:
        statement = select(Advertiser).options(selectinload(Advertiser.ads))
        if search_query:
            like = f"%{search_query}%"
            statement = statement.where(
                or_(
                    Advertiser.name.ilike(like),
                    Advertiser.telegram_username.ilike(like),
                    Advertiser.phone.ilike(like),
                    Advertiser.email.ilike(like),
                    Advertiser.comment.ilike(like),
                )
            )
        advertisers = list(
            (await session.scalars(statement.order_by(Advertiser.created_at.desc(), Advertiser.id.desc()))).all()
        )
        pin_schedule_rows = (
            await session.execute(
                select(Ad.advertiser_id, func.min(ScheduleEntry.scheduled_at))
                .join(ScheduleEntry, ScheduleEntry.ad_id == Ad.id)
                .where(ScheduleEntry.plan_kind == "advertiser_pin")
                .group_by(Ad.advertiser_id)
            )
        ).all()
        pin_schedule_by_advertiser_id = {
            int(advertiser_id): scheduled_at
            for advertiser_id, scheduled_at in pin_schedule_rows
        }
        for advertiser in advertisers:
            advertiser.pin_scheduled_at = pin_schedule_by_advertiser_id.get(advertiser.id)
        return advertisers


async def load_ad_rows(
    *,
    session_factory: async_sessionmaker[AsyncSession] | None,
    advertiser_id: int | None = None,
    chat_id: int | None = None,
    status: str | None = None,
    media_type: str | None = None,
    search_query: str = "",
    include_archived: bool = False,
) -> list[Ad]:
    if session_factory is None:
        return []

    async with session_factory() as session:
        statement = select(Ad).options(selectinload(Ad.advertiser), selectinload(Ad.chats))
        if not include_archived:
            statement = statement.where(Ad.is_archived.is_(False))
        if advertiser_id is not None:
            statement = statement.where(Ad.advertiser_id == advertiser_id)
        if chat_id is not None:
            statement = statement.join(Ad.chats).where(Chat.id == chat_id)
        if status == "active":
            statement = statement.where(Ad.is_active.is_(True), Ad.is_archived.is_(False))
        elif status == "inactive":
            statement = statement.where(Ad.is_active.is_(False), Ad.is_archived.is_(False))
        elif status == "archived":
            statement = statement.where(Ad.is_archived.is_(True))
        if media_type is not None:
            statement = statement.where(Ad.media_type == media_type)
        if search_query:
            like = f"%{search_query}%"
            statement = statement.where(
                or_(
                    Ad.title.ilike(like),
                    Ad.text.ilike(like),
                    Ad.media_path.ilike(like),
                    Ad.location_value.ilike(like),
                )
            )
        result = await session.scalars(statement.order_by(Ad.created_at.desc(), Ad.id.desc()))
        return list(result.all())


async def load_schedule_rows(
    *,
    session_factory: async_sessionmaker[AsyncSession] | None,
) -> list[ScheduleEntry]:
    if session_factory is None:
        return []

    async with session_factory() as session:
        entries = await ScheduleRepository(session).list_all()
        await _attach_schedule_execution_logs(session=session, entries=entries)
        return entries


async def _attach_schedule_execution_logs(
    *,
    session: AsyncSession,
    entries: list[ScheduleEntry],
    per_plan_limit: int = 5,
) -> None:
    if not entries:
        return

    ad_ids = {entry.ad_id for entry in entries}
    chat_ids = {entry.chat_id for entry in entries}
    statement = (
        select(PublicationLog)
        .where(
            PublicationLog.ad_id.in_(ad_ids),
            PublicationLog.chat_id.in_(chat_ids),
        )
        .order_by(PublicationLog.published_at.desc(), PublicationLog.id.desc())
    )
    logs = list((await session.scalars(statement)).all())
    logs_by_plan: dict[tuple[int, int], list[PublicationLog]] = {}
    for log in logs:
        key = (log.ad_id, log.chat_id)
        plan_logs = logs_by_plan.setdefault(key, [])
        if len(plan_logs) < per_plan_limit:
            plan_logs.append(log)

    for entry in entries:
        entry.execution_logs = logs_by_plan.get((entry.ad_id, entry.chat_id), [])


async def load_publication_log_rows(
    *,
    session_factory: async_sessionmaker[AsyncSession] | None,
    status: str | None = None,
    advertiser_id: int | None = None,
    chat_id: int | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[PublicationLog]:
    if session_factory is None:
        return []

    async with session_factory() as session:
        return await PublicationLogRepository(session).list_recent(
            status=status,
            advertiser_id=advertiser_id,
            chat_id=chat_id,
            date_from=date_from,
            date_to=date_to,
        )


async def load_publication_stats(
    *,
    session_factory: async_sessionmaker[AsyncSession] | None,
) -> PublicationStats:
    if session_factory is None:
        return PublicationStats(summary=DashboardSummary(), by_advertiser=[], by_chat=[], by_ad=[])

    async with session_factory() as session:
        summary = await load_dashboard_summary(session_factory=session_factory)
        repository = PublicationLogRepository(session)
        by_advertiser = [
            _stats_row_from_repository(row) for row in await repository.get_stats_by_advertiser()
        ]
        by_chat = [_stats_row_from_repository(row) for row in await repository.get_stats_by_chat()]
        by_ad = [_stats_row_from_repository(row) for row in await repository.get_stats_by_ad()]

    return PublicationStats(
        summary=summary,
        by_advertiser=by_advertiser,
        by_chat=by_chat,
        by_ad=by_ad,
    )


async def load_system_setting_rows(
    *,
    session_factory: async_sessionmaker[AsyncSession] | None,
) -> list[SystemSetting]:
    if session_factory is None:
        return []

    async with session_factory() as session:
        return await SystemSettingRepository(session).list_all()


async def load_system_setting_value(
    *,
    session_factory: async_sessionmaker[AsyncSession] | None,
    key: str,
    default: str,
) -> str:
    if session_factory is None:
        return default

    async with session_factory() as session:
        value = await session.scalar(select(SystemSetting.value).where(SystemSetting.key == key))
        return value or default


def _current_week_start(timezone_name: str) -> date:
    today = datetime.now(ZoneInfo(timezone_name)).date()
    return today - timedelta(days=today.weekday())


def _parse_calendar_week_start(value: str, *, timezone_name: str) -> date:
    if not value:
        return _current_week_start(timezone_name)
    try:
        selected_date = date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid calendar week date.") from exc
    return selected_date - timedelta(days=selected_date.weekday())


def _build_schedule_calendar(
    *,
    entries: list[ScheduleEntry],
    week_start: date,
    timezone_name: str,
) -> list[dict[str, object]]:
    zone = ZoneInfo(timezone_name)
    today = datetime.now(zone).date()
    weekdays = (
        "Понедельник",
        "Вторник",
        "Среда",
        "Четверг",
        "Пятница",
        "Суббота",
        "Воскресенье",
    )
    days = [
        {
            "date": week_start + timedelta(days=index),
            "date_input": (week_start + timedelta(days=index)).isoformat(),
            "date_label": (week_start + timedelta(days=index)).strftime("%d.%m"),
            "weekday": weekdays[index],
            "is_today": week_start + timedelta(days=index) == today,
            "can_add": week_start + timedelta(days=index) >= today,
            "items": [],
        }
        for index in range(7)
    ]

    for entry in entries:
        for occurrence_at in _schedule_occurrences_for_week(
            entry=entry,
            week_start=week_start,
            timezone_name=timezone_name,
        ):
            day_index = (occurrence_at.date() - week_start).days
            days[day_index]["items"].append(
                {
                    "entry": entry,
                    "occurrence_at": occurrence_at,
                    "time_label": occurrence_at.strftime("%H:%M"),
                    "datetime_input": occurrence_at.strftime("%Y-%m-%dT%H:%M"),
                    "recurrence_label": _format_recurrence_rule(entry.recurrence_rule),
                    "ends_label": _format_panel_end_date(
                        entry.ends_at,
                        timezone_name=timezone_name,
                    ),
                }
            )

    for day in days:
        day["items"].sort(
            key=lambda item: (
                item["occurrence_at"],
                item["entry"].ad.title or item["entry"].ad.text,
                item["entry"].chat.title,
            )
        )
        day["pin_count"] = sum(
            1 for item in day["items"] if item["entry"].pin_enabled
        )
    return days


def _schedule_occurrences_for_week(
    *,
    entry: ScheduleEntry,
    week_start: date,
    timezone_name: str,
) -> list[datetime]:
    zone = ZoneInfo(timezone_name)
    week_start_at = datetime.combine(week_start, time.min, tzinfo=zone)
    week_end_at = week_start_at + timedelta(days=7)
    scheduled_at = entry.scheduled_at
    if scheduled_at.tzinfo is None:
        scheduled_at = scheduled_at.replace(tzinfo=timezone.utc)
    next_local = scheduled_at.astimezone(zone)
    ends_local = None
    if entry.ends_at is not None:
        ends_at = entry.ends_at
        if ends_at.tzinfo is None:
            ends_at = ends_at.replace(tzinfo=timezone.utc)
        ends_local = ends_at.astimezone(zone)

    interval_days: int | None = None
    if entry.recurrence_rule == "weekly":
        interval_days = 7
    elif entry.recurrence_rule == "daily":
        interval_days = 1
    elif match := re.fullmatch(r"interval_days:([1-9]\d*)", entry.recurrence_rule or ""):
        interval_days = int(match.group(1))
    elif match := re.fullmatch(r"interval_weeks:([1-9]\d*)", entry.recurrence_rule or ""):
        interval_days = int(match.group(1)) * 7

    if interval_days is None:
        return (
            [next_local]
            if week_start_at <= next_local < week_end_at
            and (ends_local is None or next_local <= ends_local)
            else []
        )

    if next_local < week_start_at:
        days_behind = (week_start_at - next_local).total_seconds() / 86400
        steps = max(0, int(days_behind // interval_days))
        next_local += timedelta(days=steps * interval_days)
        while next_local < week_start_at:
            next_local += timedelta(days=interval_days)

    occurrences: list[datetime] = []
    while next_local < week_end_at and (ends_local is None or next_local <= ends_local):
        if next_local >= week_start_at:
            occurrences.append(next_local)
        next_local += timedelta(days=interval_days)
    return occurrences


def _format_calendar_week_title(week_start: date) -> str:
    week_end = week_start + timedelta(days=6)
    months = (
        "января",
        "февраля",
        "марта",
        "апреля",
        "мая",
        "июня",
        "июля",
        "августа",
        "сентября",
        "октября",
        "ноября",
        "декабря",
    )
    if week_start.month == week_end.month and week_start.year == week_end.year:
        return f"{week_start.day}–{week_end.day} {months[week_end.month - 1]} {week_end.year}"
    return (
        f"{week_start.day} {months[week_start.month - 1]} {week_start.year} – "
        f"{week_end.day} {months[week_end.month - 1]} {week_end.year}"
    )


async def load_bot_token(
    *,
    session_factory: async_sessionmaker[AsyncSession] | None,
    settings: Settings,
) -> str:
    if session_factory is None:
        return settings.bot_token

    async with session_factory() as session:
        value = await session.scalar(
            select(SystemSetting.value).where(SystemSetting.key == BOT_TOKEN_OVERRIDE_KEY)
        )
    return (value or "").strip() or settings.bot_token


async def _resolve_panel_telegram_chat(
    *,
    telegram_link: str,
    resolver: TelegramChatResolver | None,
    session_factory: async_sessionmaker[AsyncSession] | None,
    settings: Settings,
) -> TelegramChatIdentity:
    active_resolver = resolver
    owned_bot: Bot | None = None
    if active_resolver is None:
        token = await load_bot_token(session_factory=session_factory, settings=settings)
        if not token.strip():
            raise HTTPException(
                status_code=400,
                detail="Сначала настройте токен Telegram-бота в разделе «Настройки».",
            )
        try:
            owned_bot = Bot(token=token)
        except ValueError as error:
            raise HTTPException(
                status_code=400,
                detail="Сохранённый токен Telegram-бота имеет неверный формат.",
            ) from error
        active_resolver = TelegramChatResolver(owned_bot)

    try:
        return await active_resolver.resolve(telegram_link)
    except TelegramChatConnectionError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    finally:
        if owned_bot is not None:
            await owned_bot.session.close()


async def _count_active_chats(session: AsyncSession) -> int:
    return int(
        await session.scalar(select(func.count(Chat.id)).where(Chat.is_active.is_(True))) or 0
    )


async def _count_active_advertisers(session: AsyncSession) -> int:
    return int(
        await session.scalar(
            select(func.count(Advertiser.id)).where(Advertiser.is_active.is_(True))
        )
        or 0
    )


async def _count_active_ads(session: AsyncSession) -> int:
    return int(
        await session.scalar(
            select(func.count(Ad.id)).where(
                Ad.is_active.is_(True),
                Ad.is_archived.is_(False),
            )
        )
        or 0
    )


def _stats_row_from_repository(row) -> StatsRow:
    return StatsRow(
        name=row.name,
        total=row.total,
        published=row.published,
        errors=row.errors,
        deleted=row.deleted,
    )


def _clean_optional_string(value: str) -> str | None:
    value = value.strip()
    return value or None


def _humanize_error_detail(detail: object) -> str:
    detail_text = str(detail)
    messages = {
        "Location must be latitude,longitude.": (
            "Локация должна быть в формате широта,долгота. "
            "Например: 36.8121,34.6415. Ссылку на карту выбирайте как "
            "\"Ссылка на карту отдельным сообщением\" или вставляйте прямо в текст объявления."
        ),
        "Location coordinates must be numbers.": (
            "Координаты локации должны быть числами. Пример: 36.8121,34.6415."
        ),
        "location_value is required.": "Укажите корректную ссылку на карту в тексте объявления или обратитесь к разработчику.",
        "scheduled_at must not be in the past.": "Дата и время публикации не должны быть в прошлом.",
        "scheduled_at must be a valid datetime.": "Дата и время публикации указаны в неверном формате.",
        "text is required.": "Заполните текст объявления.",
        "weekly_limit must be non-negative.": "Частота публикации не может быть отрицательной.",
        "Multiple upload supports only photo and video files.": "Несколько файлов можно загрузить только как альбом из фото или видео. Документы и аудио добавляйте по одному файлу в отдельные объявления.",
        "Confirmation is required.": "Подтвердите действие перед сохранением.",
    }
    return messages.get(detail_text, detail_text)


def _clean_optional_int(value: str) -> int | None:
    value = value.strip()
    if not value:
        return None
    try:
        return int(value)
    except ValueError as error:
        raise HTTPException(status_code=400, detail="Invalid integer value.") from error


def _validate_bot_token(value: str) -> None:
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", value.strip()):
        raise HTTPException(status_code=400, detail="BOT_TOKEN has invalid format.")


def _require_non_empty(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail=f"{field_name} is required.")
    return cleaned


def _parse_required_int(value: str, field_name: str) -> int:
    cleaned = _require_non_empty(value, field_name)
    try:
        return int(cleaned)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=f"{field_name} must be an integer.") from error


def _parse_non_negative_int(value: str, field_name: str) -> int:
    parsed = _parse_required_int(value or "0", field_name)
    if parsed < 0:
        raise HTTPException(status_code=400, detail=f"{field_name} must be non-negative.")
    return parsed


def _parse_optional_positive_int(value: str, field_name: str) -> int | None:
    parsed = _clean_optional_int(value)
    if parsed is not None and parsed <= 0:
        raise HTTPException(status_code=400, detail=f"{field_name} must be positive.")
    return parsed


def _parse_bool(value: str) -> bool:
    cleaned = value.strip().lower()
    if cleaned in {"true", "1", "yes", "on"}:
        return True
    if cleaned in {"false", "0", "no", "off"}:
        return False
    raise HTTPException(status_code=400, detail="Invalid boolean value.")


def _require_confirm(value: str) -> None:
    if value.strip().lower() != "yes":
        raise HTTPException(status_code=400, detail="Confirmation is required.")


def _validate_media_type(value: str) -> str:
    cleaned = value.strip() or "text"
    allowed = {"text", "photo", "video", "document", "audio", "album", "auto"}
    if cleaned not in allowed:
        raise HTTPException(status_code=400, detail="Unsupported media type.")
    return cleaned


def _resolve_media_type(
    *,
    media_type: str,
    media_path: str,
    uploaded_media: list[dict[str, str]] | None = None,
) -> str:
    cleaned_type = _validate_media_type(media_type)
    if cleaned_type != "auto":
        return cleaned_type

    cleaned_path = _clean_optional_string(media_path)
    if uploaded_media:
        if len(uploaded_media) > 1:
            item_types = [
                _infer_media_type_from_name(
                    item.get("file_name", ""),
                    content_type=item.get("content_type"),
                )
                for item in uploaded_media
            ]
            if any(item_type not in {"photo", "video"} for item_type in item_types):
                raise HTTPException(
                    status_code=400,
                    detail="Multiple upload supports only photo and video files.",
                )
            return "album"
        first_upload = uploaded_media[0]
        return _infer_media_type_from_name(
            first_upload.get("file_name", ""),
            content_type=first_upload.get("content_type"),
        )
    if cleaned_path is None:
        return "text"
    if cleaned_path.startswith("["):
        return "album"
    if cleaned_path.startswith("{"):
        try:
            parsed = json.loads(cleaned_path)
        except json.JSONDecodeError as error:
            raise HTTPException(status_code=400, detail="media_path must contain valid JSON.") from error
        if isinstance(parsed, dict):
            return _validate_media_type(str(parsed.get("type") or "document"))
        if isinstance(parsed, list):
            return "album"
        return "document"
    return _infer_media_type_from_name(cleaned_path)


def _infer_media_type_from_name(value: str, *, content_type: str | None = None) -> str:
    normalized_content_type = (content_type or "").split(";", maxsplit=1)[0].strip().lower()
    if normalized_content_type.startswith("image/"):
        return "photo"
    if normalized_content_type.startswith("video/"):
        return "video"
    if normalized_content_type.startswith("audio/"):
        return "audio"
    if normalized_content_type in {"application/pdf", "application/msword"}:
        return "document"

    lowered = value.split("?", maxsplit=1)[0].split("#", maxsplit=1)[0].lower()
    suffix = Path(lowered).suffix
    if suffix in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        return "photo"
    if suffix in {".mp4", ".mov", ".m4v", ".webm", ".avi", ".mkv"}:
        return "video"
    if suffix in {".mp3", ".m4a", ".ogg", ".wav", ".flac"}:
        return "audio"
    if suffix:
        return "document"
    return "document"


def _normalize_media_path(
    *,
    media_type: str,
    media_path: str,
    uploaded_media: list[dict[str, str]] | None = None,
) -> str | None:
    cleaned = _clean_optional_string(media_path)
    if media_type == "text":
        return cleaned
    if uploaded_media:
        if media_type == "album":
            payload = []
            for item in uploaded_media:
                normalized_item = {
                    "type": _infer_media_type_from_name(
                        item["file_name"],
                        content_type=item.get("content_type"),
                    ),
                    "source": "local_upload",
                    "path": item["path"],
                    "file_name": item["file_name"],
                    "content_type": item.get("content_type"),
                }
                if item.get("public_url"):
                    normalized_item["public_url"] = item["public_url"]
                payload.append(normalized_item)
            return json.dumps(payload)
        if len(uploaded_media) != 1:
            raise HTTPException(
                status_code=400,
                detail="Multiple upload must be saved as an album.",
            )
        first_upload = uploaded_media[0]
        normalized_item = {
            "type": media_type,
            "source": "local_upload",
            "path": first_upload["path"],
            "file_name": first_upload["file_name"],
            "content_type": first_upload.get("content_type"),
        }
        if first_upload.get("public_url"):
            normalized_item["public_url"] = first_upload["public_url"]
        return json.dumps(normalized_item)
    if cleaned is None:
        raise HTTPException(status_code=400, detail="media_path is required for media ads.")

    if cleaned.startswith("{") or cleaned.startswith("["):
        try:
            json.loads(cleaned)
        except json.JSONDecodeError as error:
            raise HTTPException(status_code=400, detail="media_path must contain valid JSON.") from error
        return cleaned

    if media_type == "album":
        raise HTTPException(status_code=400, detail="Album media_path must be a JSON list.")
    return json.dumps({"type": media_type, "file_id": cleaned})


async def _store_media_uploads(
    *,
    media_storage_dir: Path,
    uploads: list[UploadFile] | None,
) -> list[dict[str, str]] | None:
    stored_uploads: list[dict[str, str]] = []
    for upload in uploads or []:
        stored_upload = await _store_media_upload(
            media_storage_dir=media_storage_dir,
            upload=upload,
        )
        if stored_upload is not None:
            stored_uploads.append(stored_upload)
    return stored_uploads or None


async def _store_media_upload(
    *,
    media_storage_dir: Path,
    upload: UploadFile | None,
) -> dict[str, str] | None:
    if upload is None or not upload.filename:
        return None

    original_name = Path(upload.filename).name
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", original_name).strip("._")
    if not safe_name:
        raise HTTPException(status_code=400, detail="Uploaded file name is invalid.")

    media_storage_dir.mkdir(parents=True, exist_ok=True)
    target_path = media_storage_dir / f"{uuid4().hex}_{safe_name}"
    content = await upload.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    target_path.write_bytes(content)
    return {
        "source": "local_upload",
        "type": _infer_media_type_from_name(
            original_name,
            content_type=upload.content_type,
        ),
        "path": str(target_path.resolve()),
        "file_name": original_name,
        "content_type": upload.content_type or "",
    }


def _delete_local_media_files(
    *,
    media_storage_dir: Path,
    stored_media_values: list[str],
) -> None:
    media_root = media_storage_dir.resolve()
    for stored_value in stored_media_values:
        try:
            payload = json.loads(stored_value)
        except (TypeError, json.JSONDecodeError):
            continue

        items = payload if isinstance(payload, list) else [payload]
        for item in items:
            if not isinstance(item, dict) or item.get("source") != "local_upload":
                continue
            path_value = item.get("path")
            if not isinstance(path_value, str) or not path_value.strip():
                continue
            candidate = Path(path_value).resolve()
            if not candidate.is_relative_to(media_root):
                continue
            try:
                candidate.unlink(missing_ok=True)
            except OSError:
                continue


def _validate_location_type(value: str) -> str | None:
    cleaned = _clean_optional_string(value)
    if cleaned is None:
        return None
    if cleaned not in {"telegram_location", "map_link"}:
        raise HTTPException(status_code=400, detail="Unsupported location type.")
    return cleaned


def _validate_location_value(location_type: str, location_value: str) -> str | None:
    cleaned_type = _validate_location_type(location_type)
    cleaned_value = _clean_optional_string(location_value)
    if cleaned_type is None:
        return None
    if cleaned_value is None:
        raise HTTPException(status_code=400, detail="location_value is required.")
    if cleaned_type == "telegram_location":
        parts = [part.strip() for part in cleaned_value.split(",", maxsplit=1)]
        if len(parts) != 2:
            raise HTTPException(status_code=400, detail="Location must be latitude,longitude.")
        try:
            float(parts[0])
            float(parts[1])
        except ValueError as error:
            raise HTTPException(status_code=400, detail="Location coordinates must be numbers.") from error
    return cleaned_value


def _validate_recurrence_rule(value: str) -> str | None:
    cleaned = _clean_optional_string(value)
    if cleaned is None:
        return None
    if cleaned not in {"daily", "weekly"} and not re.fullmatch(
        r"interval_(days|weeks):[1-9]\d*",
        cleaned,
    ):
        raise HTTPException(status_code=400, detail="Unsupported recurrence rule.")
    return cleaned


def _build_recurrence_rule(
    *,
    kind: str,
    interval: str,
    legacy_rule: str = "",
) -> str | None:
    if legacy_rule:
        return _validate_recurrence_rule(legacy_rule)
    cleaned_kind = kind.strip().lower() or "none"
    if cleaned_kind == "none":
        return None
    parsed_interval = _parse_optional_positive_int(interval or "1", "recurrence_interval") or 1
    if cleaned_kind == "days":
        return "daily" if parsed_interval == 1 else f"interval_days:{parsed_interval}"
    if cleaned_kind == "weeks":
        days = parsed_interval * 7
        return f"interval_days:{days}"
    raise HTTPException(status_code=400, detail="Unsupported recurrence kind.")


def _resolve_schedule_recurrence(
    *,
    recurrence_mode: str,
    recurrence_kind: str,
    recurrence_interval: str,
    legacy_rule: str,
) -> str | None:
    cleaned_mode = recurrence_mode.strip().lower()
    if cleaned_mode == "weekly":
        return "weekly"
    if cleaned_mode == "once":
        return None
    if cleaned_mode:
        raise HTTPException(status_code=400, detail="Unsupported recurrence mode.")
    return _build_recurrence_rule(
        kind=recurrence_kind,
        interval=recurrence_interval,
        legacy_rule=legacy_rule,
    )


def _parse_schedule_form_datetime(
    *,
    scheduled_at: str,
    schedule_date: str,
    schedule_time: str,
    timezone_name: str,
) -> datetime:
    if scheduled_at.strip():
        return _parse_panel_datetime_or_now(scheduled_at, timezone_name=timezone_name)
    return _parse_panel_datetime_or_now(
        f"{_require_non_empty(schedule_date, 'schedule_date')}T"
        f"{_require_non_empty(schedule_time, 'schedule_time')}",
        timezone_name=timezone_name,
    )


def _parse_schedule_end_date(value: str, *, timezone_name: str) -> datetime | None:
    cleaned = _clean_optional_string(value)
    if cleaned is None:
        return None
    try:
        parsed_date = date.fromisoformat(cleaned)
    except ValueError as error:
        raise HTTPException(status_code=400, detail="Дата окончания заполнена неверно.") from error
    local_end = datetime.combine(parsed_date, time.max, tzinfo=ZoneInfo(timezone_name))
    return local_end.astimezone(timezone.utc).replace(tzinfo=None)


def _parse_advertiser_end_date(value: str) -> date | None:
    cleaned = _clean_optional_string(value)
    if cleaned is None:
        return None
    try:
        return date.fromisoformat(cleaned)
    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail="Дата окончания рекламы заполнена неверно.",
        ) from error


def _validate_schedule_window(scheduled_at: datetime, ends_at: datetime | None) -> None:
    normalized_scheduled_at = scheduled_at
    if normalized_scheduled_at.tzinfo is not None:
        normalized_scheduled_at = normalized_scheduled_at.astimezone(timezone.utc).replace(
            tzinfo=None
        )
    if ends_at is not None and normalized_scheduled_at > ends_at:
        raise HTTPException(
            status_code=400,
            detail="Дата окончания не может быть раньше первой публикации.",
        )


def _parse_clock_time(value: str, field_name: str) -> time:
    try:
        return time.fromisoformat(_require_non_empty(value, field_name))
    except ValueError as error:
        raise HTTPException(status_code=400, detail="Время заполнено неверно.") from error


def _build_auto_distribution_slots(
    *,
    ad_ids: list[int],
    week_start: date,
    publications_per_ad: int,
    start_time: time,
    end_time: time,
    timezone_name: str,
) -> list[tuple[int, datetime]]:
    if end_time <= start_time:
        raise HTTPException(
            status_code=400,
            detail="Конец временного окна должен быть позже его начала.",
        )

    zone = ZoneInfo(timezone_name)
    now_local = datetime.now(zone)
    available_days: list[date] = []
    for offset in range(7):
        day = week_start + timedelta(days=offset)
        day_end = datetime.combine(day, end_time, tzinfo=zone)
        if day_end > now_local + timedelta(minutes=1):
            available_days.append(day)
    if not available_days:
        raise HTTPException(
            status_code=400,
            detail="В выбранной неделе не осталось будущего времени для публикаций.",
        )

    ordered_ads = [
        ad_id
        for _ in range(publications_per_ad)
        for ad_id in ad_ids
    ]
    grouped: dict[date, list[int]] = {day: [] for day in available_days}
    total_slots = len(ordered_ads)
    for index, ad_id in enumerate(ordered_ads):
        day_index = min(
            len(available_days) - 1,
            (index * len(available_days)) // total_slots,
        )
        grouped[available_days[day_index]].append(ad_id)

    slots: list[tuple[int, datetime]] = []
    for day in available_days:
        day_ads = grouped[day]
        if not day_ads:
            continue
        first_at = datetime.combine(day, start_time, tzinfo=zone)
        last_at = datetime.combine(day, end_time, tzinfo=zone)
        if day == now_local.date() and first_at <= now_local:
            first_at = (now_local + timedelta(minutes=2)).replace(second=0, microsecond=0)
        if first_at > last_at:
            raise HTTPException(
                status_code=400,
                detail="На сегодня не осталось времени в выбранном диапазоне.",
            )
        span_seconds = (last_at - first_at).total_seconds()
        for index, ad_id in enumerate(day_ads):
            fraction = index / max(len(day_ads) - 1, 1)
            slot_at = first_at + timedelta(seconds=round(span_seconds * fraction))
            slots.append((ad_id, slot_at.replace(second=0, microsecond=0)))
    return slots


def _schedule_redirect_url(return_week: str) -> str:
    try:
        parsed_week = date.fromisoformat(return_week)
    except ValueError:
        return "/schedule"
    return f"/schedule?week={parsed_week.isoformat()}"


def _format_recurrence_rule(value: str | None) -> str:
    if value is None:
        return "Без повтора"
    if value == "daily":
        return "Каждые 1 дн."
    if value == "weekly":
        return "Еженедельно"
    match = re.fullmatch(r"interval_(days|weeks):([1-9]\d*)", value)
    if match is None:
        return value
    days = int(match.group(2))
    if match.group(1) == "weeks":
        days *= 7
    return f"Каждые {days} дн."


def _recurrence_kind(value: str | None) -> str:
    if value is None:
        return "days"
    if value == "daily" or value.startswith("interval_days:"):
        return "days"
    if value == "weekly" or value.startswith("interval_weeks:"):
        return "days"
    return "days"


def _recurrence_interval(value: str | None) -> int:
    if value in {None, "daily", "weekly"}:
        return 7 if value == "weekly" else 1
    match = re.fullmatch(r"interval_(days|weeks):([1-9]\d*)", value)
    if match is None:
        return 1
    interval = int(match.group(2))
    return interval * 7 if match.group(1) == "weeks" else interval


def _validate_schedule_status(value: str) -> str:
    cleaned = _require_non_empty(value, "status")
    if cleaned not in {"scheduled", "paused"}:
        raise HTTPException(status_code=400, detail="Unsupported schedule status.")
    return cleaned


def _ensure_manual_schedule_entry(entry: ScheduleEntry | None) -> None:
    if entry is None:
        raise HTTPException(status_code=404, detail="Schedule entry not found.")
    if entry.plan_kind == "advertiser_pin":
        raise HTTPException(
            status_code=400,
            detail="Advertiser pin schedule must be changed in advertiser settings.",
        )


def _validate_optional_filter(value: str, allowed: set[str]) -> str | None:
    cleaned = _clean_optional_string(value)
    if cleaned is None:
        return None
    if cleaned not in allowed:
        raise HTTPException(status_code=400, detail="Unsupported filter value.")
    return cleaned


def _parse_optional_date(
    value: str,
    *,
    timezone_name: str,
    end_of_day: bool = False,
) -> datetime | None:
    cleaned = _clean_optional_string(value)
    if cleaned is None:
        return None
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError as error:
        raise HTTPException(status_code=400, detail="date filter must be a valid date.") from error
    parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
    if end_of_day:
        return parsed + timedelta(days=1) - timedelta(microseconds=1)
    return parsed


def _clean_int_list(values: list[str]) -> list[int]:
    cleaned_values: list[int] = []
    seen_values: set[int] = set()
    for value in values:
        if not value.strip():
            continue
        parsed_value = _parse_required_int(value, "chat_ids")
        if parsed_value not in seen_values:
            seen_values.add(parsed_value)
            cleaned_values.append(parsed_value)
    return cleaned_values


def _parse_panel_datetime(value: str, *, timezone_name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(_require_non_empty(value, "scheduled_at"))
    except ValueError as error:
        raise HTTPException(status_code=400, detail="scheduled_at must be a valid datetime.") from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
    return parsed.astimezone(timezone.utc).replace(tzinfo=None)


def _parse_future_panel_datetime(value: str, *, timezone_name: str) -> datetime:
    parsed = _parse_panel_datetime(value, timezone_name=timezone_name)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    if parsed < now_utc - timedelta(minutes=2):
        raise HTTPException(status_code=400, detail="scheduled_at must not be in the past.")
    return parsed


def _parse_panel_datetime_or_now(
    value: str,
    *,
    timezone_name: str,
    publish_immediately: bool = False,
) -> datetime:
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    if publish_immediately:
        return now_utc

    parsed = _parse_panel_datetime(value, timezone_name=timezone_name)
    if parsed < now_utc - timedelta(minutes=2):
        return now_utc
    return parsed


def _parse_next_weekly_panel_datetime(value: str, *, timezone_name: str) -> datetime:
    parsed = _parse_panel_datetime(value, timezone_name=timezone_name)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    while parsed < now_utc - timedelta(minutes=2):
        parsed += timedelta(days=7)
    return parsed


def _format_panel_datetime(value: datetime, *, timezone_name: str) -> str:
    if value.tzinfo is None:
        local_value = value.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(timezone_name))
    else:
        local_value = value.astimezone(ZoneInfo(timezone_name))
    return local_value.strftime("%d.%m.%Y %H:%M")


def _format_panel_datetime_input(value: datetime, *, timezone_name: str) -> str:
    if value.tzinfo is None:
        local_value = value.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(timezone_name))
    else:
        local_value = value.astimezone(ZoneInfo(timezone_name))
    return local_value.strftime("%Y-%m-%dT%H:%M")


def _format_panel_end_date(value: datetime | None, *, timezone_name: str) -> str:
    if value is None:
        return "Без ограничения"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(ZoneInfo(timezone_name)).strftime("%d.%m.%Y")


def _format_panel_end_date_input(value: datetime | None, *, timezone_name: str) -> str:
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(ZoneInfo(timezone_name)).strftime("%Y-%m-%d")


def _format_timezone_label(timezone_name: str) -> str:
    labels = {
        "Asia/Yekaterinburg": "UTC+5 Екатеринбург",
        "Europe/Moscow": "UTC+3 Москва",
        "UTC": "UTC+3 Istanbul",
        "Europe/Helsinki": "UTC+3 Хельсинки",
        "UTC": "UTC+0",
    }
    return labels.get(timezone_name, f"{_timezone_offset_label(timezone_name)} — {timezone_name}")


def _timezone_options() -> list[dict[str, str]]:
    now_utc = datetime.now(timezone.utc)
    options: list[tuple[int, str, dict[str, str]]] = []
    for name in available_timezones():
        try:
            zone_now = now_utc.astimezone(ZoneInfo(name))
            offset = zone_now.utcoffset()
        except Exception:
            continue
        if offset is None:
            offset_minutes = 0
        else:
            offset_minutes = int(offset.total_seconds() // 60)
        options.append(
            (
                offset_minutes,
                name,
                {"name": name, "label": f"{_format_utc_offset(offset_minutes)} — {name}"},
            )
        )
    return [option for _, _, option in sorted(options, key=lambda item: (item[0], item[1]))]


def _timezone_offset_label(timezone_name: str) -> str:
    try:
        offset = datetime.now(timezone.utc).astimezone(ZoneInfo(timezone_name)).utcoffset()
    except Exception:
        return "UTC"
    if offset is None:
        return "UTC"
    return _format_utc_offset(int(offset.total_seconds() // 60))


def _format_utc_offset(total_minutes: int) -> str:
    sign = "+" if total_minutes >= 0 else "-"
    absolute_minutes = abs(total_minutes)
    hours, minutes = divmod(absolute_minutes, 60)
    return f"UTC{sign}{hours}" if minutes == 0 else f"UTC{sign}{hours}:{minutes:02d}"


def _has_configured_database_url(settings: Settings) -> bool:
    default_database_url = Settings.model_fields["database_url"].default
    return settings.database_url != default_database_url
