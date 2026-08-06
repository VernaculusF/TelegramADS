from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


def _build_panel_client(app: object) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    )


async def _close_panel_test_resources(client: AsyncClient, engine: object) -> None:
    await client.aclose()
    await engine.dispose()
    await asyncio.sleep(0.01)


class FakePanelChatResolver:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def resolve(self, telegram_link: str):
        self.calls.append(telegram_link)
        if not telegram_link.strip():
            connection_module = __import__(
                "telegram_ads.core.chat_connection",
                fromlist=["TelegramChatConnectionError"],
            )
            raise connection_module.TelegramChatConnectionError(
                "Укажите публичную ссылку на Telegram-чат."
            )
        username = "updated_panel_chat" if "updated" in telegram_link else "panel_chat"
        chat_id = -100777 if username == "updated_panel_chat" else -100501
        title = "Panel Chat" if username == "panel_chat" else "Panel Chat From Telegram"
        return SimpleNamespace(
            telegram_chat_id=chat_id,
            title=title,
            username=username,
            public_link=f"https://t.me/{username}",
        )


@pytest.mark.asyncio
async def test_panel_app_renders_dashboard_shell() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    client = _build_panel_client(app_module.build_panel_app())

    response = await client.get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "TelegramADS CRM" in response.text
    assert "Рекламодатели" in response.text
    assert "Объявления" in response.text
    assert "Расписание" in response.text
    assert "Журнал" in response.text
    assert 'class="crm-shell"' in response.text
    assert 'class="crm-sidebar"' in response.text
    assert 'class="hero' not in response.text
    assert "/static/panel.css" in response.text
    await client.aclose()


@pytest.mark.asyncio
async def test_panel_dashboard_links_to_critical_sections() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    client = _build_panel_client(app_module.build_panel_app())

    response = await client.get("/")

    assert response.status_code == 200
    for path in [
        "/chats",
        "/advertisers",
        "/ads",
        "/schedule",
        "/publication-log",
        "/stats",
        "/settings",
    ]:
        assert f'href="{path}"' in response.text
    await client.aclose()


@pytest.mark.asyncio
async def test_panel_pages_render_shared_navigation() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    client = _build_panel_client(app_module.build_panel_app())
    routes = [
        "/",
        "/chats",
        "/advertisers",
        "/ads",
        "/schedule",
        "/publication-log",
        "/stats",
        "/settings",
    ]

    for route in routes:
        response = await client.get(route)

        assert response.status_code == 200
        assert response.text.count('class="panel-nav"') == 1
        for path in routes:
            assert f'href="{path}"' in response.text

    await client.aclose()


@pytest.mark.asyncio
async def test_panel_health_endpoint_returns_ok() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    client = _build_panel_client(app_module.build_panel_app())

    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    await client.aclose()


@pytest.mark.asyncio
async def test_panel_chats_page_lists_creates_and_toggles_chats() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__("telegram_ads.storage.models", fromlist=["Chat"])

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        session.add(models_module.Chat(title="Seed Chat", telegram_chat_id=-100500))
        await session.commit()

    resolver = FakePanelChatResolver()
    client = _build_panel_client(
        app_module.build_panel_app(
            session_factory=session_factory,
            telegram_chat_resolver=resolver,
        )
    )

    list_response = await client.get("/chats")
    assert list_response.status_code == 200
    assert "Seed Chat" in list_response.text
    assert "Активен" in list_response.text
    assert 'name="telegram_chat_id"' not in list_response.text
    assert "определятся автоматически" in list_response.text

    create_response = await client.post(
        "/chats",
        data={"telegram_link": "https://t.me/panel_chat"},
        follow_redirects=False,
    )
    assert create_response.status_code == 303
    assert create_response.headers["location"] == "/chats"

    created_page = await client.get("/chats")
    assert "Panel Chat" in created_page.text
    assert "-100501" in created_page.text

    async with session_factory() as session:
        created_chat = (
            await session.scalars(
                select(models_module.Chat).where(models_module.Chat.title == "Panel Chat")
            )
        ).one()

    toggle_response = await client.post(
        f"/chats/{created_chat.id}/toggle",
        data={"is_active": "false", "confirm": "yes"},
        follow_redirects=False,
    )
    assert toggle_response.status_code == 303

    update_response = await client.post(
        f"/chats/{created_chat.id}/update",
        data={
            "title": "Panel Chat Updated",
            "telegram_link": "https://t.me/updated_panel_chat",
            "confirm": "yes",
        },
        follow_redirects=False,
    )
    assert update_response.status_code == 303

    toggled_page = await client.get("/chats")
    assert "Отключен" in toggled_page.text
    assert "Panel Chat Updated" in toggled_page.text
    assert "-100777" in toggled_page.text
    assert resolver.calls == [
        "https://t.me/panel_chat",
        "https://t.me/updated_panel_chat",
    ]
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_chat_delete_removes_chat_and_related_crm_rows() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "ScheduleEntry"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Chat Delete Advertiser")
        chat = models_module.Chat(title="Chat To Delete", telegram_chat_id=-1009901)
        ad = models_module.Ad(advertiser=advertiser, text="Chat delete ad", media_type="text")
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.flush()
        session.add_all(
            [
                models_module.ScheduleEntry(
                    ad_id=ad.id,
                    chat_id=chat.id,
                    scheduled_at=datetime.fromisoformat("2099-07-06T12:00:00+03:00"),
                    status="scheduled",
                ),
            ]
        )
        await session.commit()
        chat_id = chat.id

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))

    try:
        page = await client.get("/chats")
        assert page.status_code == 200
        assert "Chat To Delete" in page.text
        assert "Удалить чат" in page.text

        missing_confirm_response = await client.post(
            f"/chats/{chat_id}/delete",
            follow_redirects=False,
        )
        assert missing_confirm_response.status_code == 400

        response = await client.post(
            f"/chats/{chat_id}/delete",
            data={"confirm": "yes"},
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/chats"

        async with session_factory() as session:
            assert await session.get(models_module.Chat, chat_id) is None
            remaining_entries = list(
                (await session.scalars(select(models_module.ScheduleEntry))).all()
            )
            remaining_ads = list((await session.scalars(select(models_module.Ad))).all())

        assert remaining_entries == []
        assert len(remaining_ads) == 1

        deleted_page = await client.get("/chats")
        assert "Chat To Delete" not in deleted_page.text
    finally:
        await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_chats_actions_render_in_compact_row_menu() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__("telegram_ads.storage.models", fromlist=["Chat"])

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        session.add(models_module.Chat(title="Menu Chat", telegram_chat_id=-100506))
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))

    try:
        response = await client.get("/chats")

        assert response.status_code == 200
        assert "Menu Chat" in response.text
        assert 'class="row-menu"' in response.text
        assert 'aria-label="Chat actions"' in response.text
        assert 'class="row-menu-panel"' in response.text
    finally:
        await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_advertisers_page_lists_creates_and_toggles_advertisers() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )

    class FakeRemovalGateway:
        def __init__(self) -> None:
            self.deleted: list[tuple[int, int]] = []

        async def delete_message(
            self,
            chat_id: int,
            message_id: int,
            *,
            chat_username: str | None = None,
        ) -> bool:
            self.deleted.append((chat_id, message_id))
            return True

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Seed Advertiser", telegram_username="seed")
        chat = models_module.Chat(title="Removal Chat", telegram_chat_id=-100701)
        ad = models_module.Ad(advertiser=advertiser, text="Removal Ad", media_type="text")
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.flush()
        session.add(
            models_module.PublicationLog(
                ad_id=ad.id,
                advertiser_id=advertiser.id,
                chat_id=chat.id,
                telegram_message_id=777,
                status="published",
                pin_status="not_pinned",
            )
        )
        await session.commit()

    removal_gateway = FakeRemovalGateway()
    client = _build_panel_client(
        app_module.build_panel_app(
            session_factory=session_factory,
            message_removal_gateway=removal_gateway,
        )
    )

    list_response = await client.get("/advertisers")
    assert list_response.status_code == 200
    assert "Seed Advertiser" in list_response.text
    assert "Активен" in list_response.text

    create_response = await client.post(
        "/advertisers",
        data={
            "name": "Panel Advertiser",
            "telegram_username": "panel_adv",
            "phone": "+900000000",
            "email": "panel@example.test",
            "comment": "Created from panel",
            "advertising_end_date": "2026-08-01",
        },
        follow_redirects=False,
    )
    assert create_response.status_code == 303
    assert create_response.headers["location"] == "/advertisers"

    created_page = await client.get("/advertisers")
    assert "Panel Advertiser" in created_page.text
    assert "panel@example.test" in created_page.text
    assert "Created from panel" in created_page.text
    assert "01.08.2026" in created_page.text
    assert 'data-label="Комментарий"' in created_page.text

    async with session_factory() as session:
        created_advertiser = (
            await session.scalars(
                select(models_module.Advertiser).where(
                    models_module.Advertiser.name == "Panel Advertiser"
                )
            )
        ).one()

    toggle_response = await client.post(
        f"/advertisers/{created_advertiser.id}/toggle",
        data={"is_active": "false", "confirm": "yes"},
        follow_redirects=False,
    )
    assert toggle_response.status_code == 303

    toggled_page = await client.get("/advertisers")
    assert "Отключен" in toggled_page.text

    update_response = await client.post(
        f"/advertisers/{created_advertiser.id}/update",
        data={
            "name": "Panel Advertiser Updated",
            "telegram_username": "panel_adv_new",
            "phone": "",
            "email": "updated-panel@example.test",
            "comment": "Updated from panel",
            "advertising_end_date": "2026-08-15",
            "confirm": "yes",
        },
        follow_redirects=False,
    )
    assert update_response.status_code == 303

    edited_page = await client.get("/advertisers")
    assert "Panel Advertiser Updated" in edited_page.text
    assert "updated-panel@example.test" in edited_page.text
    assert "Updated from panel" in edited_page.text
    assert "15.08.2026" in edited_page.text

    removal_response = await client.post(
        "/advertisers/1/remove-messages",
        data={"chat_id": "1", "confirm": "yes"},
        follow_redirects=False,
    )
    assert removal_response.status_code == 303
    assert removal_response.headers["location"] == "/advertisers?removed=1&failed=0"
    assert removal_gateway.deleted == [(-100701, 777)]

    async with session_factory() as session:
        log = (
            await session.scalars(
                select(models_module.PublicationLog).where(
                    models_module.PublicationLog.telegram_message_id == 777
                )
            )
        ).one()
        assert log.status == "deleted"

    removal_result_page = await client.get("/advertisers?removed=1&failed=0")
    assert "Удалено сообщений: 1" in removal_result_page.text
    assert "Часть сообщений не удалена" not in removal_result_page.text

    failed_removal_result_page = await client.get("/advertisers?removed=0&failed=3")
    assert "Удалено сообщений: 0. Ошибок удаления: 3." in failed_removal_result_page.text
    assert "Часть сообщений не удалена" in failed_removal_result_page.text
    assert "старше 48 часов" in failed_removal_result_page.text
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_advertiser_delete_removes_crm_data_without_telegram_delete(
    tmp_path: Path,
) -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog", "ScheduleEntry"],
    )

    class FakeRemovalGateway:
        def __init__(self) -> None:
            self.deleted: list[tuple[int, int]] = []

        async def delete_message(
            self,
            chat_id: int,
            message_id: int,
            *,
            chat_username: str | None = None,
        ) -> bool:
            self.deleted.append((chat_id, message_id))
            return True

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    media_file = tmp_path / "delete-me.png"
    media_file.write_bytes(b"temporary-media")

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Delete Me Advertiser")
        chat = models_module.Chat(title="Delete Chat", telegram_chat_id=-100702)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Delete Me Ad",
            media_type="photo",
            media_path=json.dumps(
                {
                    "type": "photo",
                    "source": "local_upload",
                    "path": str(media_file.resolve()),
                    "file_name": media_file.name,
                }
            ),
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.flush()
        session.add_all(
            [
                models_module.ScheduleEntry(
                    ad_id=ad.id,
                    chat_id=chat.id,
                    scheduled_at=datetime.fromisoformat("2026-07-06T12:00:00+03:00"),
                    status="scheduled",
                ),
                models_module.PublicationLog(
                    ad_id=ad.id,
                    advertiser_id=advertiser.id,
                    chat_id=chat.id,
                    telegram_message_id=778,
                    status="published",
                    pin_status="not_pinned",
                ),
            ]
        )
        await session.commit()
        advertiser_id = advertiser.id

    removal_gateway = FakeRemovalGateway()
    client = _build_panel_client(
        app_module.build_panel_app(
            session_factory=session_factory,
            message_removal_gateway=removal_gateway,
            media_storage_dir=tmp_path,
        )
    )

    response = await client.post(
        f"/advertisers/{advertiser_id}/delete",
        data={"confirm": "yes"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/advertisers"
    assert removal_gateway.deleted == []

    async with session_factory() as session:
        assert await session.get(models_module.Advertiser, advertiser_id) is None
        remaining_ads = list((await session.scalars(select(models_module.Ad))).all())
        remaining_entries = list((await session.scalars(select(models_module.ScheduleEntry))).all())
        remaining_logs = list((await session.scalars(select(models_module.PublicationLog))).all())
        remaining_chats = list((await session.scalars(select(models_module.Chat))).all())

    assert remaining_ads == []
    assert remaining_entries == []
    assert remaining_logs == []
    assert len(remaining_chats) == 1
    assert not media_file.exists()

    page = await client.get("/advertisers")
    assert "Delete Me Advertiser" not in page.text
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_advertiser_search_is_client_side_without_page_submit() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    client = _build_panel_client(app_module.build_panel_app())

    response = await client.get("/advertisers")

    assert response.status_code == 200
    assert 'data-live-search="advertisers"' in response.text
    assert "requestSubmit()" not in response.text
    assert 'href="/advertisers">Сбросить' not in response.text
    await client.aclose()


@pytest.mark.asyncio
async def test_panel_advertiser_update_does_not_create_pin_plan() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "ScheduleEntry"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Weekly CRM Advertiser")
        first_chat = models_module.Chat(title="First pin chat", telegram_chat_id=-100810)
        second_chat = models_module.Chat(title="Second pin chat", telegram_chat_id=-100811)
        ad = models_module.Ad(advertiser=advertiser, title="Weekly material", text="Weekly material", media_type="text")
        ad.chats.extend([first_chat, second_chat])
        session.add_all([advertiser, first_chat, second_chat, ad])
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))
    response = await client.post(
        "/advertisers/1/update",
        data={
            "name": "Weekly CRM Advertiser",
            "telegram_username": "",
            "phone": "",
            "email": "",
            "comment": "",
            "pin_ad_id": "1",
            "pin_scheduled_at": "2026-07-13T12:30",
            "pin_duration_days": "3",
            "pin_unpin_mode": "duration",
            "confirm": "yes",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    async with session_factory() as session:
        advertiser = await session.get(models_module.Advertiser, 1)
        entries = list((await session.scalars(select(models_module.ScheduleEntry))).all())

    assert advertiser.pin_ad_id is None
    assert entries == []
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_advertisers_actions_render_in_compact_row_menu() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__("telegram_ads.storage.models", fromlist=["Advertiser"])

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        session.add(models_module.Advertiser(name="Menu Advertiser"))
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))

    response = await client.get("/advertisers")

    assert response.status_code == 200
    assert 'class="row-menu"' in response.text
    assert 'aria-label="Действия рекламодателя"' in response.text
    assert "⋯" in response.text
    assert 'class="row-menu-panel"' in response.text
    assert "Удалить рекламу из Telegram" in response.text
    assert "Удалить из CRM" in response.text
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_ads_actions_render_in_compact_row_menu() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "ScheduleEntry"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Menu Advertiser")
        chat = models_module.Chat(title="Menu Chat", telegram_chat_id=-100706)
        ad = models_module.Ad(advertiser=advertiser, title="Menu Ad", text="Menu Ad", media_type="text")
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))

    try:
        response = await client.get("/ads")

        assert response.status_code == 200
        assert "Menu Ad" in response.text
        assert 'class="row-menu"' in response.text
        assert 'aria-label="Действия объявления"' in response.text
        assert 'class="row-menu-panel"' in response.text
    finally:
        await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_ads_page_lists_creates_and_toggles_ads() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Seed Advertiser")
        chat = models_module.Chat(title="Seed Chat", telegram_chat_id=-100700)
        session.add_all([advertiser, chat])
        await session.flush()
        ad = models_module.Ad(
            advertiser_id=advertiser.id,
            text="Seed Ad",
            media_type="text",
            weekly_limit=2,
            pin_enabled=False,
            pin_duration_minutes=45,
        )
        ad.chats.append(chat)
        session.add(ad)
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))

    list_response = await client.get("/ads")
    assert list_response.status_code == 200
    assert "Seed Ad" in list_response.text
    assert "Seed Advertiser" in list_response.text
    assert 'name="publish_immediately"' not in list_response.text
    assert 'name="weekly_limit"' not in list_response.text
    assert 'name="pin_enabled"' not in list_response.text
    assert 'name="chat_ids"' in list_response.text
    assert "Открыть календарь" in list_response.text
    assert 'class="panel-form edit-form ad-form" method="post" action="/ads/1/update"' in list_response.text
    assert "Редактирование объявления" in list_response.text
    assert "Отдельная геоточка" not in list_response.text
    assert 'name="location_type"' not in list_response.text
    assert 'data-label="Геоточка"' not in list_response.text
    assert "Чат, время, повтор, срок размещения и закрепление" in list_response.text
    assert ">Удалить<" in list_response.text
    assert 'danger-button" type="submit">Архив' not in list_response.text

    create_response = await client.post(
        "/ads",
        data={
            "advertiser_id": "1",
            "text": "Panel Ad",
            "media_type": "photo",
            "media_path": "panel-photo-file-id",
            "weekly_limit": "3",
            "pin_enabled": "true",
            "pin_duration_days": "7",
            "chat_ids": ["1"],
            "publish_next": "schedule",
            "scheduled_at": "2099-07-06T12:00",
        },
        follow_redirects=False,
    )
    assert create_response.status_code == 303
    assert create_response.headers["location"] == "/ads"

    created_page = await client.get("/ads")
    assert "Panel Ad" in created_page.text
    assert "Фото" in created_page.text
    assert "3 в неделю" not in created_page.text

    async with session_factory() as session:
        created_ad = (
            await session.scalars(
                select(models_module.Ad).where(models_module.Ad.text == "Panel Ad")
            )
        ).one()
        assert json.loads(created_ad.media_path) == {
            "type": "photo",
            "file_id": "panel-photo-file-id",
        }
        assert created_ad.location_type is None
        assert created_ad.location_value is None
        assert created_ad.pin_enabled is False
        assert created_ad.pin_duration_minutes is None
        assert created_ad.pin_until_next is False
        assert created_ad.weekly_limit == 0
        assert list(
            (
                await session.execute(
                    select(models_module.ad_chat_link).where(
                        models_module.ad_chat_link.c.ad_id == created_ad.id
                    )
                )
        ).all()
        ) == [(created_ad.id, 1)]
        created_plans = list(
            (
                await session.scalars(
                    select(models_module.ScheduleEntry)
                    .where(
                        models_module.ScheduleEntry.ad_id == created_ad.id,
                        models_module.ScheduleEntry.chat_id == 1,
                    )
                    .order_by(models_module.ScheduleEntry.scheduled_at)
                )
            ).all()
        )
        assert created_plans == []

    second_pin_response = await client.post(
        "/ads",
        data={
            "advertiser_id": "1",
            "title": "Second pinned ad",
            "text": "Every enabled ad publication may be pinned.",
            "pin_enabled": "true",
            "chat_ids": ["1"],
            "publish_next": "ads",
        },
        follow_redirects=False,
    )
    assert second_pin_response.status_code == 303

    async with session_factory() as session:
        pinned_ads = list(
            (
                await session.scalars(
                    select(models_module.Ad).where(models_module.Ad.pin_enabled.is_(True))
                )
            ).all()
        )
        assert pinned_ads == []

    update_response = await client.post(
        f"/ads/{created_ad.id}/update",
        data={
            "advertiser_id": "1",
            "text": "Panel Ad Updated",
            "media_type": "document",
            "media_path": '{"type":"document","file_id":"panel-document-file-id"}',
            "weekly_limit": "4",
            "pin_enabled": "false",
            "pin_duration_minutes": "",
            "chat_ids": ["1"],
            "confirm": "yes",
        },
        follow_redirects=False,
    )
    assert update_response.status_code == 303

    async with session_factory() as session:
        updated_ad = await session.get(models_module.Ad, created_ad.id)
        assert updated_ad is not None
        assert updated_ad.text == "Panel Ad Updated"
        assert updated_ad.media_type == "document"
        assert json.loads(updated_ad.media_path) == {
            "type": "document",
            "file_id": "panel-document-file-id",
        }
        assert updated_ad.location_type is None
        assert updated_ad.location_value is None
        assert updated_ad.weekly_limit == 0
        updated_plans = list(
            (
                await session.scalars(
                    select(models_module.ScheduleEntry)
                    .where(
                        models_module.ScheduleEntry.ad_id == created_ad.id,
                        models_module.ScheduleEntry.chat_id == 1,
                    )
                    .order_by(models_module.ScheduleEntry.scheduled_at)
                )
            ).all()
        )
        assert updated_plans == []
    assert updated_ad.pin_enabled is False

    duplicate_response = await client.post(
        f"/ads/{created_ad.id}/duplicate",
        data={"confirm": "yes"},
        follow_redirects=False,
    )
    assert duplicate_response.status_code == 303

    async with session_factory() as session:
        duplicated_ads = list(
            (
                await session.scalars(
                    select(models_module.Ad).where(models_module.Ad.text == "Panel Ad Updated")
                )
            ).all()
        )
        assert len(duplicated_ads) == 2

    toggle_response = await client.post(
        f"/ads/{created_ad.id}/toggle",
        data={"is_active": "false", "confirm": "yes"},
        follow_redirects=False,
    )
    assert toggle_response.status_code == 303

    toggled_page = await client.get("/ads")
    assert "Выключен" in toggled_page.text

    archive_response = await client.post(
        f"/ads/{created_ad.id}/archive",
        data={"confirm": "yes"},
        follow_redirects=False,
    )
    assert archive_response.status_code == 303

    archived_page = await client.get("/ads?status=archived")
    assert archived_page.status_code == 200
    assert "Архив" in archived_page.text
    async with session_factory() as session:
        archived_schedules = list(
            (
                await session.scalars(
                    select(models_module.ScheduleEntry).where(
                        models_module.ScheduleEntry.ad_id == created_ad.id
                    )
                )
            ).all()
        )
        assert archived_schedules == []
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_ads_page_accepts_title_and_media_upload(tmp_path) -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Upload Advertiser")
        chat = models_module.Chat(title="Upload Chat", telegram_chat_id=-100701)
        session.add_all([advertiser, chat])
        await session.commit()

    client = _build_panel_client(
        app_module.build_panel_app(
            session_factory=session_factory,
            media_storage_dir=tmp_path,
        )
    )

    response = await client.post(
        "/ads",
        data={
            "advertiser_id": "1",
            "title": "Example Advertiser summer terrace",
            "text": "Example Advertiser\nhttps://t.me/example_advertiser",
            "media_type": "photo",
            "location_type": "",
            "location_value": "",
            "weekly_limit": "2",
            "pin_enabled": "false",
            "pin_duration_minutes": "",
            "chat_ids": ["1"],
        },
        files={"media_upload": ("sushi.jpg", b"fake-image-bytes", "image/jpeg")},
        follow_redirects=False,
    )

    assert response.status_code == 303

    async with session_factory() as session:
        ad = (await session.scalars(select(models_module.Ad))).one()
        media_payload = json.loads(ad.media_path)
        original_media_path = ad.media_path

        assert ad.title == "Example Advertiser summer terrace"
        assert media_payload["type"] == "photo"
        assert media_payload["source"] == "local_upload"
        assert media_payload["file_name"] == "sushi.jpg"
        assert Path(media_payload["path"]).exists()

    update_response = await client.post(
        "/ads/1/update",
        data={
            "advertiser_id": "1",
            "title": "Example Advertiser updated",
            "text": "Updated text without re-uploading photo",
            "media_type": "auto",
            "media_path": "",
            "weekly_limit": "3",
            "pin_enabled": "true",
            "pin_duration_days": "7",
            "chat_ids": ["1"],
            "confirm": "yes",
        },
        follow_redirects=False,
    )
    assert update_response.status_code == 303

    async with session_factory() as session:
        updated_ad = (await session.scalars(select(models_module.Ad))).one()

        assert updated_ad.title == "Example Advertiser updated"
        assert updated_ad.text == "Updated text without re-uploading photo"
        assert updated_ad.media_type == "photo"
        assert updated_ad.media_path == original_media_path
        assert updated_ad.pin_enabled is False
        assert updated_ad.pin_duration_minutes is None
        assert updated_ad.pin_until_next is False

    page = await client.get("/ads")
    assert "Example Advertiser updated" in page.text
    assert 'data-text-format="bold"' in page.text
    assert 'data-text-format="link"' in page.text
    assert 'button.addEventListener("mousedown"' in page.text
    assert "Оформление сохраняется для всех будущих публикаций объявления." in page.text
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_ads_page_accepts_multiple_uploaded_photos_as_album(tmp_path) -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Album Advertiser")
        chat = models_module.Chat(title="Album Chat", telegram_chat_id=-100705)
        session.add_all([advertiser, chat])
        await session.commit()

    client = _build_panel_client(
        app_module.build_panel_app(
            session_factory=session_factory,
            media_storage_dir=tmp_path,
        )
    )

    try:
        page = await client.get("/ads")
        assert 'name="media_upload" type="file" multiple' in page.text
        assert 'data-media-order' in page.text

        response = await client.post(
            "/ads",
            data={
                "advertiser_id": "1",
                "title": "Album ad",
                "text": "Несколько фото в одном объявлении",
                "media_type": "auto",
                "location_type": "",
                "location_value": "",
                "weekly_limit": "0",
                "pin_enabled": "false",
                "pin_duration_minutes": "",
                "chat_ids": ["1"],
            },
            files=[
                ("media_upload", ("first.jpg", b"first-image", "image/jpeg")),
                ("media_upload", ("second.png", b"second-image", "image/png")),
            ],
            follow_redirects=False,
        )

        assert response.status_code == 303

        async with session_factory() as session:
            ad = (await session.scalars(select(models_module.Ad))).one()
            media_payload = json.loads(ad.media_path)

        assert ad.media_type == "album"
        assert [item["type"] for item in media_payload] == ["photo", "photo"]
        assert [item["source"] for item in media_payload] == ["local_upload", "local_upload"]
        assert [item["file_name"] for item in media_payload] == ["first.jpg", "second.png"]
        assert all(Path(item["path"]).exists() for item in media_payload)

        media_response = await client.get(f"/media/{Path(media_payload[0]['path']).name}")
        assert media_response.status_code == 200
        assert media_response.content == b"first-image"
    finally:
        await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_ads_page_save_only_does_not_create_schedule() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Advertiser", "Chat", "ScheduleEntry"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with session_factory() as session:
        session.add_all([
            models_module.Advertiser(name="Draft Advertiser"),
            models_module.Chat(title="Draft Chat", telegram_chat_id=-100732),
        ])
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))
    try:
        response = await client.post(
            "/ads",
            data={
                "advertiser_id": "1",
                "title": "Draft Ad",
                "text": "Draft publication must not be scheduled.",
                "weekly_limit": "2",
                "chat_ids": ["1"],
                "publish_next": "ads",
            },
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/ads"
        async with session_factory() as session:
            assert list((await session.scalars(select(models_module.ScheduleEntry))).all()) == []
    finally:
        await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_ads_page_ignores_legacy_schedule_fields() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with session_factory() as session:
        session.add_all([
            models_module.Advertiser(name="Duplicate chat advertiser"),
            models_module.Chat(title="Duplicate chat", telegram_chat_id=-100734),
        ])
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))
    try:
        response = await client.post(
            "/ads",
            data={
                "advertiser_id": "1",
                "title": "Duplicate chat ids",
                "text": "The same chat was selected twice.",
                "weekly_limit": "2",
                "chat_ids": ["1", "1"],
                "publish_next": "ads",
            },
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/ads"
        async with session_factory() as session:
            links = list((await session.execute(select(models_module.ad_chat_link))).all())
        assert links == [(1, 1)]
    finally:
        await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_ads_page_never_schedules_from_legacy_immediate_fields() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "ScheduleEntry"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Immediate Advertiser")
        chat = models_module.Chat(title="Immediate Chat", telegram_chat_id=-100733)
        session.add_all([advertiser, chat])
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))

    try:
        response = await client.post(
            "/ads",
            data={
                "advertiser_id": "1",
                "title": "Immediate Ad",
                "text": "Immediate publication ad",
                "media_type": "auto",
                "weekly_limit": "1",
                "pin_enabled": "false",
                "chat_ids": ["1"],
                "publish_next": "schedule",
                "publish_immediately": "true",
                "scheduled_at": "2000-01-01T10:00",
                "recurrence_interval": "1",
            },
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/ads"

        async with session_factory() as session:
            assert list(
                (await session.scalars(select(models_module.ScheduleEntry))).all()
            ) == []
    finally:
        await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_schedule_auto_distribution_generates_independent_weekly_slots() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Advertiser", "Chat", "ScheduleEntry"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        session.add_all(
            [
                models_module.Advertiser(name="Weekly Advertiser"),
                models_module.Chat(title="Weekly Chat", telegram_chat_id=-100735),
            ]
        )
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))
    try:
        ad_response = await client.post(
            "/ads",
            data={
                "advertiser_id": "1",
                "title": "Three weekly publications",
                "text": "Publish this material three times every week.",
                "media_type": "text",
            },
            follow_redirects=False,
        )
        assert ad_response.status_code == 303

        response = await client.post(
            "/schedule/auto-distribute",
            data={
                "ad_ids": ["1"],
                "chat_id": "1",
                "publications_per_ad": "3",
                "week_start": "2099-07-20",
                "start_time": "12:00",
                "end_time": "18:00",
                "recurrence_mode": "weekly",
                "end_date": "2099-09-30",
                "return_week": "2099-07-20",
            },
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/schedule?week=2099-07-20"

        async with session_factory() as session:
            entries = list(
                (
                    await session.scalars(
                        select(models_module.ScheduleEntry).order_by(
                            models_module.ScheduleEntry.scheduled_at,
                        )
                    )
                ).all()
            )
            assert len(entries) == 3
            assert [entry.recurrence_rule for entry in entries] == ["weekly"] * 3
            assert [entry.pin_enabled for entry in entries] == [False] * 3
            assert all(entry.ends_at is not None for entry in entries)
            assert [entry.scheduled_at for entry in entries] == [
                datetime(2099, 7, 20, 12, 0),
                datetime(2099, 7, 22, 12, 0),
                datetime(2099, 7, 24, 12, 0),
            ]
            entries[0].pin_enabled = True
            await session.commit()

        repeated_response = await client.post(
            "/schedule/auto-distribute",
            data={
                "ad_ids": ["1"],
                "chat_id": "1",
                "publications_per_ad": "3",
                "week_start": "2099-07-20",
                "start_time": "12:00",
                "end_time": "18:00",
                "recurrence_mode": "weekly",
                "end_date": "2099-09-30",
                "return_week": "2099-07-20",
            },
            follow_redirects=False,
        )
        assert repeated_response.status_code == 303
        async with session_factory() as session:
            repeated_entries = list(
                (
                    await session.scalars(
                        select(models_module.ScheduleEntry).order_by(
                            models_module.ScheduleEntry.scheduled_at,
                        )
                    )
                ).all()
            )
            assert len(repeated_entries) == 3
            assert repeated_entries[0].pin_enabled is True

        calendar_page = await client.get("/schedule?week=2099-07-20")
        assert calendar_page.status_code == 200
        assert calendar_page.text.count('action="/schedule/') >= 3
        assert calendar_page.text.count("calendar-add-button") == 7
        assert "30.09.2099" in calendar_page.text
    finally:
        await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_ads_page_rejects_multiple_non_album_uploads(tmp_path) -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Advertiser", "Chat"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        session.add_all(
            [
                models_module.Advertiser(name="Invalid Album Advertiser"),
                models_module.Chat(title="Invalid Album Chat", telegram_chat_id=-100706),
            ]
        )
        await session.commit()

    client = _build_panel_client(
        app_module.build_panel_app(
            session_factory=session_factory,
            media_storage_dir=tmp_path,
        )
    )

    try:
        response = await client.post(
            "/ads",
            data={
                "advertiser_id": "1",
                "title": "Invalid album ad",
                "text": "Несколько документов нельзя отправить как альбом",
                "media_type": "auto",
                "weekly_limit": "0",
                "pin_enabled": "false",
                "chat_ids": ["1"],
            },
            files=[
                ("media_upload", ("first.pdf", b"first-doc", "application/pdf")),
                ("media_upload", ("second.pdf", b"second-doc", "application/pdf")),
            ],
            follow_redirects=False,
        )

        assert response.status_code == 400
        assert "text/html" in response.headers["content-type"]
        assert "Несколько файлов можно загрузить только как альбом из фото или видео" in response.text
    finally:
        await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_ads_page_auto_detects_media_without_manual_media_type(tmp_path) -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Auto Media Advertiser")
        chat = models_module.Chat(title="Auto Media Chat", telegram_chat_id=-100703)
        session.add_all([advertiser, chat])
        await session.commit()

    client = _build_panel_client(
        app_module.build_panel_app(
            session_factory=session_factory,
            media_storage_dir=tmp_path,
        )
    )

    page = await client.get("/ads")
    assert "Тип медиа" not in page.text
    assert "Вложения" in page.text
    assert 'name="recurrence_interval"' not in page.text
    assert 'data-emoji-preview="text"' in page.text
    assert "Публикаций в неделю" not in page.text
    assert "Чат, время, повтор, срок размещения и закрепление" in page.text

    response = await client.post(
        "/ads",
        data={
            "advertiser_id": "1",
            "title": "Auto photo",
            "text": "Long customer ad\nhttps://t.me/example_advertiser",
            "media_type": "auto",
            "location_type": "",
            "location_value": "",
            "weekly_limit": "0",
            "pin_enabled": "false",
            "pin_duration_minutes": "",
            "chat_ids": ["1"],
        },
        files={"media_upload": ("sushi-photo.jpg", b"fake-image-bytes", "image/jpeg")},
        follow_redirects=False,
    )
    assert response.status_code == 303

    response = await client.post(
        "/ads",
        data={
            "advertiser_id": "1",
            "title": "Auto video",
            "text": "Video ad",
            "media_type": "auto",
            "media_path": "https://example.test/video.mp4",
            "location_type": "",
            "location_value": "",
            "weekly_limit": "0",
            "pin_enabled": "false",
            "pin_duration_minutes": "",
            "chat_ids": ["1"],
        },
        follow_redirects=False,
    )
    assert response.status_code == 303

    async with session_factory() as session:
        ads = list((await session.scalars(select(models_module.Ad).order_by(models_module.Ad.id))).all())

    assert [ad.media_type for ad in ads] == ["photo", "video"]
    assert json.loads(ads[0].media_path)["type"] == "photo"
    assert json.loads(ads[1].media_path) == {
        "type": "video",
        "file_id": "https://example.test/video.mp4",
    }
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_ad_text_preserves_customer_emoji() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Emoji Advertiser")
        chat = models_module.Chat(title="Emoji Chat", telegram_chat_id=-100704)
        session.add_all([advertiser, chat])
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))
    ad_text = "Example Advertiser 🫂\nhttps://t.me/example_advertiser"

    response = await client.post(
        "/ads",
        data={
            "advertiser_id": "1",
            "title": "Emoji ad",
            "text": ad_text,
            "media_type": "auto",
            "weekly_limit": "0",
            "pin_enabled": "false",
            "chat_ids": ["1"],
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    async with session_factory() as session:
        ad = (await session.scalars(select(models_module.Ad))).one()
        assert ad.text == ad_text

    page = await client.get("/ads")
    assert "🫂" in page.text
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_schedule_page_lists_creates_and_updates_entries() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "ScheduleEntry"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Schedule Advertiser")
        chat = models_module.Chat(title="Schedule Chat", telegram_chat_id=-100800)
        session.add_all([advertiser, chat])
        await session.flush()
        ad = models_module.Ad(
            advertiser_id=advertiser.id,
            text="Schedule Ad",
            media_type="text",
        )
        ad.chats.append(chat)
        session.add(ad)
        await session.flush()
        session.add(
            models_module.ScheduleEntry(
                ad_id=ad.id,
                chat_id=chat.id,
                scheduled_at=datetime.fromisoformat("2099-07-05T12:30:00+00:00"),
                recurrence_rule="interval_days:7",
                status="scheduled",
            )
        )
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))

    list_response = await client.get("/schedule?week=2099-07-05")
    assert list_response.status_code == 200
    assert "Schedule Ad" in list_response.text
    assert "Schedule Chat" in list_response.text
    assert 'name="recurrence_kind"' not in list_response.text
    assert "Выбранная неделя" in list_response.text
    assert 'class="weekly-calendar"' in list_response.text
    assert list_response.text.count("calendar-add-button") == 7
    assert 'action="/schedule/auto-distribute"' in list_response.text
    assert 'value="published"' not in list_response.text
    assert "Активен" in list_response.text

    create_response = await client.post(
        "/schedule",
        data={
            "ad_id": "1",
            "chat_id": "1",
            "schedule_date": "2099-07-06",
            "schedule_time": "15:45",
            "recurrence_mode": "weekly",
            "end_date": "2099-09-30",
            "pin_enabled": "true",
            "return_week": "2099-07-06",
        },
        follow_redirects=False,
    )
    assert create_response.status_code == 303
    assert create_response.headers["location"] == "/schedule?week=2099-07-06"

    duplicate_response = await client.post(
        "/schedule",
        data={
            "ad_id": "1",
            "chat_id": "1",
            "schedule_date": "2099-07-06",
            "schedule_time": "15:45",
            "recurrence_mode": "weekly",
            "end_date": "2099-09-30",
            "pin_enabled": "true",
            "return_week": "2099-07-06",
        },
        follow_redirects=False,
    )
    assert duplicate_response.status_code == 303

    created_page = await client.get("/schedule?week=2099-07-06")
    assert 'value="2099-07-06T15:45"' in created_page.text
    assert "15:45" in created_page.text

    async with session_factory() as session:
        entries_after_create = list((await session.scalars(select(models_module.ScheduleEntry))).all())
        assert len(entries_after_create) == 2
        created_entry = max(entries_after_create, key=lambda entry: entry.id)
        assert created_entry.recurrence_rule == "weekly"
        assert created_entry.pin_enabled is True
        assert created_entry.ends_at is not None
        assert created_entry.scheduled_at.hour == 15
        assert created_entry.scheduled_at.minute == 45

    status_response = await client.post(
        f"/schedule/{created_entry.id}/status",
        data={"status": "paused", "confirm": "yes", "return_week": "2099-07-06"},
        follow_redirects=False,
    )
    assert status_response.status_code == 303

    updated_page = await client.get("/schedule?week=2099-07-06")
    assert "Пауза" in updated_page.text

    update_response = await client.post(
        f"/schedule/{created_entry.id}/update",
        data={
            "ad_id": "1",
            "chat_id": "1",
            "scheduled_at": "2099-07-06T12:30",
            "recurrence_mode": "weekly",
            "end_date": "2099-10-31",
            "pin_enabled": "false",
            "status": "scheduled",
            "confirm": "yes",
            "return_week": "2099-07-06",
        },
        follow_redirects=False,
    )
    assert update_response.status_code == 303

    async with session_factory() as session:
        edited_entry = await session.get(models_module.ScheduleEntry, created_entry.id)
        assert edited_entry is not None
        assert edited_entry.scheduled_at.hour == 12
        assert edited_entry.scheduled_at.minute == 30
        assert edited_entry.recurrence_rule == "weekly"
        assert edited_entry.pin_enabled is False
        assert edited_entry.ends_at is not None
        assert edited_entry.status == "scheduled"
        assert edited_entry.last_error is None

    delete_response = await client.post(
        f"/schedule/{created_entry.id}/delete",
        data={"confirm": "yes", "return_week": "2099-07-06"},
        follow_redirects=False,
    )
    assert delete_response.status_code == 303
    assert delete_response.headers["location"] == "/schedule?week=2099-07-06"

    async with session_factory() as session:
        assert await session.get(models_module.ScheduleEntry, created_entry.id) is None

    deleted_page = await client.get("/schedule?week=2099-07-06")
    assert 'value="2099-07-06T12:30"' not in deleted_page.text
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_schedule_actions_and_execution_render_in_compact_row_menu() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog", "ScheduleEntry"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Execution Advertiser")
        chat = models_module.Chat(title="Execution Chat", telegram_chat_id=-100807)
        ad = models_module.Ad(
            advertiser=advertiser,
            title="Execution Ad",
            text="Execution Ad",
            media_type="text",
        )
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.flush()
        session.add(
            models_module.ScheduleEntry(
                ad_id=ad.id,
                chat_id=chat.id,
                scheduled_at=datetime.fromisoformat("2099-07-05T12:30:00+00:00"),
                recurrence_rule="interval_days:7",
                status="scheduled",
            )
        )
        session.add_all(
            [
                models_module.PublicationLog(
                    ad_id=ad.id,
                    advertiser_id=advertiser.id,
                    chat_id=chat.id,
                    telegram_message_id=777,
                    status="published",
                    pin_status="pinned",
                    published_at=datetime.fromisoformat("2026-07-05T12:30:00+00:00"),
                ),
                models_module.PublicationLog(
                    ad_id=ad.id,
                    advertiser_id=advertiser.id,
                    chat_id=chat.id,
                    telegram_message_id=None,
                    status="error",
                    pin_status="not_pinned",
                    error_message="Execution test error",
                    published_at=datetime.fromisoformat("2026-07-04T12:30:00+00:00"),
                ),
            ]
        )
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))

    try:
        response = await client.get("/schedule?week=2099-07-05")

        assert response.status_code == 200
        assert "Execution Ad" in response.text
        assert 'class="row-menu"' in response.text
        assert 'aria-label="Действия с публикацией"' in response.text
        assert 'data-plan-execution-panel="true"' in response.text
        assert "Execution test error" in response.text
        assert "777" in response.text
    finally:
        await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_forms_reject_invalid_values_and_missing_confirmations() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Validation Advertiser")
        chat = models_module.Chat(title="Validation Chat", telegram_chat_id=-100902)
        session.add_all([advertiser, chat])
        await session.flush()
        ad = models_module.Ad(advertiser=advertiser, text="Validation Ad", media_type="text")
        ad.chats.append(chat)
        session.add(ad)
        await session.commit()

    client = _build_panel_client(
        app_module.build_panel_app(
            session_factory=session_factory,
            telegram_chat_resolver=FakePanelChatResolver(),
        )
    )

    blank_chat_response = await client.post(
        "/chats",
        data={"telegram_link": "   "},
        follow_redirects=False,
    )
    assert blank_chat_response.status_code == 400

    invalid_ad_response = await client.post(
        "/ads",
        data={
            "advertiser_id": "1",
            "text": "   ",
            "media_type": "text",
            "weekly_limit": "-1",
        },
        follow_redirects=False,
    )
    assert invalid_ad_response.status_code == 400

    invalid_location_response = await client.post(
        "/ads",
        data={
            "advertiser_id": "1",
            "text": "Location validation ad",
            "media_type": "auto",
            "location_type": "telegram_location",
            "location_value": "https://maps.app.goo.gl/example-location",
            "weekly_limit": "1",
            "pin_enabled": "false",
        },
        follow_redirects=False,
    )
    assert invalid_location_response.status_code == 400
    assert "text/html" in invalid_location_response.headers["content-type"]
    assert "Локация должна быть в формате широта,долгота" in invalid_location_response.text
    assert '{"detail"' not in invalid_location_response.text

    invalid_schedule_response = await client.post(
        "/schedule",
        data={
            "ad_id": "1",
            "chat_id": "1",
            "scheduled_at": "not-a-date",
            "recurrence_rule": "hourly",
        },
        follow_redirects=False,
    )
    assert invalid_schedule_response.status_code == 400

    past_schedule_response = await client.post(
        "/schedule",
        data={
            "ad_id": "1",
            "chat_id": "1",
            "scheduled_at": "2000-01-01T10:00",
            "recurrence_interval": "1",
        },
        follow_redirects=False,
    )
    assert past_schedule_response.status_code == 303
    assert past_schedule_response.headers["location"] == "/schedule"

    async with session_factory() as session:
        past_schedule_entry = (
            await session.scalars(
                select(models_module.ScheduleEntry).where(
                    models_module.ScheduleEntry.ad_id == 1,
                    models_module.ScheduleEntry.chat_id == 1,
                )
            )
        ).one()
        assert past_schedule_entry.scheduled_at >= datetime.now(timezone.utc).replace(
            tzinfo=None
        ) - timedelta(minutes=2)

    past_ad_schedule_response = await client.post(
        "/ads",
        data={
            "advertiser_id": "1",
            "text": "Past scheduled ad",
            "media_type": "auto",
            "weekly_limit": "1",
            "pin_enabled": "false",
            "chat_ids": ["1"],
            "publish_next": "schedule",
            "scheduled_at": "2000-01-01T10:00",
            "recurrence_interval": "1",
        },
        follow_redirects=False,
    )
    assert past_ad_schedule_response.status_code == 303
    assert past_ad_schedule_response.headers["location"] == "/ads"

    async with session_factory() as session:
        assert list(
            (
                await session.scalars(
                    select(models_module.ScheduleEntry).where(
                        models_module.ScheduleEntry.ad.has(text="Past scheduled ad")
                    )
                )
            ).all()
        ) == []

    missing_confirm_response = await client.post(
        "/ads/1/toggle",
        data={"is_active": "false"},
        follow_redirects=False,
    )
    assert missing_confirm_response.status_code == 400
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_publication_log_page_lists_and_filters_entries() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Log Advertiser")
        chat = models_module.Chat(title="Log Chat", telegram_chat_id=-100900)
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Log Ad",
            media_type="text",
        )
        session.add_all([advertiser, chat, ad])
        await session.flush()
        session.add_all(
            [
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=chat,
                    telegram_message_id=1001,
                    status="published",
                    pin_status="pinned",
                    published_at=datetime.fromisoformat("2026-07-05T09:15:00+03:00"),
                ),
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=chat,
                    telegram_message_id=None,
                    status="error",
                    pin_status="not_pinned",
                    error_message="Telegram API failed",
                    published_at=datetime.fromisoformat("2026-07-05T10:20:00+03:00"),
                ),
            ]
        )
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))

    list_response = await client.get("/publication-log")
    assert list_response.status_code == 200
    assert "Log Ad" in list_response.text
    assert "Log Advertiser" in list_response.text
    assert "Log Chat" in list_response.text
    assert "Опубликовано" in list_response.text
    assert "error" in list_response.text
    assert "Telegram API failed" in list_response.text

    filtered_response = await client.get("/publication-log?status=error")
    assert filtered_response.status_code == 200
    assert "Telegram API failed" in filtered_response.text
    assert "1001" not in filtered_response.text

    scoped_response = await client.get(
        "/publication-log?advertiser_id=1&chat_id=1&date_from=2026-07-05&date_to=2026-07-05"
    )
    assert scoped_response.status_code == 200
    assert "Log Ad" in scoped_response.text
    assert "Log Chat" in scoped_response.text
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_stats_page_renders_publication_totals_by_advertiser_and_chat() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Stats Advertiser")
        chat = models_module.Chat(title="Stats Chat", telegram_chat_id=-100901)
        ad = models_module.Ad(advertiser=advertiser, text="Stats Ad", media_type="text")
        session.add_all([advertiser, chat, ad])
        await session.flush()
        session.add_all(
            [
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=chat,
                    telegram_message_id=2001,
                    status="published",
                    pin_status="pinned",
                ),
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=chat,
                    telegram_message_id=None,
                    status="error",
                    pin_status="not_pinned",
                    error_message="failed",
                ),
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=chat,
                    telegram_message_id=2002,
                    status="deleted",
                    pin_status="unpinned",
                ),
            ]
        )
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))

    response = await client.get("/stats")

    assert response.status_code == 200
    assert "Статистика" in response.text
    assert "Stats Advertiser" in response.text
    assert "Stats Chat" in response.text
    assert "Stats Ad" in response.text
    assert "По объявлениям" in response.text
    assert 'data-metric="total-publications">3<' in response.text
    assert 'data-metric="published-publications">1<' in response.text
    assert 'data-metric="error-publications">1<' in response.text
    assert 'data-metric="deleted-publications">1<' in response.text
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_stats_reset_clears_history_without_touching_crm_entities() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        advertiser = models_module.Advertiser(name="Stats Reset Advertiser")
        chat = models_module.Chat(title="Stats Reset Chat", telegram_chat_id=-100902)
        ad = models_module.Ad(advertiser=advertiser, text="Stats Reset Ad", media_type="text")
        session.add_all([advertiser, chat, ad])
        await session.flush()
        session.add(
            models_module.PublicationLog(
                ad=ad,
                advertiser=advertiser,
                chat=chat,
                status="published",
                pin_status="not_pinned",
            )
        )
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))
    response = await client.post("/stats/reset", data={"confirm": "yes"}, follow_redirects=False)

    assert response.status_code == 303
    async with session_factory() as session:
        assert await session.scalar(select(func.count(models_module.PublicationLog.id))) == 0
        assert await session.scalar(select(func.count(models_module.Advertiser.id))) == 1
        assert await session.scalar(select(func.count(models_module.Ad.id))) == 1
        assert await session.scalar(select(func.count(models_module.Chat.id))) == 1
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_settings_page_lists_and_updates_system_settings() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__("telegram_ads.storage.models", fromlist=["SystemSetting"])

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        session.add(
            models_module.SystemSetting(
                key="default_timezone",
                value="UTC",
                description="Project timezone",
            )
        )
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))

    list_response = await client.get("/settings")
    assert list_response.status_code == 200
    assert "Настройки" in list_response.text
    assert "default_timezone" in list_response.text
    assert "UTC" in list_response.text

    update_response = await client.post(
        "/settings",
        data={
            "key": "default_timezone",
            "value": "Asia/Yekaterinburg",
            "description": "Project timezone",
        },
        follow_redirects=False,
    )
    assert update_response.status_code == 303
    assert update_response.headers["location"] == "/settings"

    updated_page = await client.get("/settings")
    assert "Asia/Yekaterinburg" in updated_page.text

    async with session_factory() as session:
        setting = (
            await session.scalars(
                select(models_module.SystemSetting).where(
                    models_module.SystemSetting.key == "default_timezone"
                )
            )
        ).one()
    assert setting.value == "Asia/Yekaterinburg"
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_settings_updates_bot_token_without_exposing_existing_value() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__("telegram_ads.storage.models", fromlist=["SystemSetting"])

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        session.add(
            models_module.SystemSetting(
                key="bot_token_override",
                value="1234567890:existing_secret_token_value",
                description="Telegram BotFather token.",
            )
        )
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))

    list_response = await client.get("/settings")
    assert list_response.status_code == 200
    assert "bot_token_override" in list_response.text
    assert "existing_secret_token_value" not in list_response.text
    assert 'name="value"' in list_response.text
    assert 'type="password"' in list_response.text

    blank_response = await client.post(
        "/settings",
        data={
            "key": "bot_token_override",
            "value": "",
            "description": "Telegram BotFather token.",
        },
        follow_redirects=False,
    )
    assert blank_response.status_code == 303

    async with session_factory() as session:
        unchanged = (
            await session.scalars(
                select(models_module.SystemSetting).where(
                    models_module.SystemSetting.key == "bot_token_override"
                )
            )
        ).one()
    assert unchanged.value == "1234567890:existing_secret_token_value"

    update_response = await client.post(
        "/settings",
        data={
            "key": "bot_token_override",
            "value": "9876543210:new_secret_token_value_12345",
            "description": "Telegram BotFather token.",
        },
        follow_redirects=False,
    )
    assert update_response.status_code == 303

    async with session_factory() as session:
        updated = (
            await session.scalars(
                select(models_module.SystemSetting).where(
                    models_module.SystemSetting.key == "bot_token_override"
                )
            )
        ).one()
    assert updated.value == "9876543210:new_secret_token_value_12345"
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_dashboard_renders_real_summary_from_repositories() -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__("telegram_ads.storage.database", fromlist=["init_models"])
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Ad", "Advertiser", "Chat", "PublicationLog"],
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    await database_module.init_models(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with session_factory() as session:
        active_chat = models_module.Chat(title="Active Chat", telegram_chat_id=-1001)
        inactive_chat = models_module.Chat(
            title="Inactive Chat",
            telegram_chat_id=-1002,
            is_active=False,
        )
        advertiser = models_module.Advertiser(name="Active Advertiser")
        inactive_advertiser = models_module.Advertiser(
            name="Inactive Advertiser",
            is_active=False,
        )
        ad = models_module.Ad(
            advertiser=advertiser,
            text="Dashboard ad",
            media_type="text",
            is_active=True,
            is_archived=False,
        )
        archived_ad = models_module.Ad(
            advertiser=advertiser,
            text="Archived ad",
            media_type="text",
            is_active=False,
            is_archived=True,
        )
        active_chat.ads.append(ad)
        session.add_all([active_chat, inactive_chat, advertiser, inactive_advertiser, ad, archived_ad])
        await session.flush()
        session.add_all(
            [
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=active_chat,
                    telegram_message_id=1,
                    status="published",
                    pin_status="not_pinned",
                ),
                models_module.PublicationLog(
                    ad=ad,
                    advertiser=advertiser,
                    chat=active_chat,
                    telegram_message_id=None,
                    status="error",
                    pin_status="not_pinned",
                    error_message="failed",
                ),
            ]
        )
        await session.commit()

    client = _build_panel_client(app_module.build_panel_app(session_factory=session_factory))
    response = await client.get("/")

    assert response.status_code == 200
    assert "Чаты" in response.text
    assert "Рекламодатели" in response.text
    assert "Объявления" in response.text
    assert "Опубликовано" in response.text
    assert "Ошибки" in response.text
    assert "Удалено" in response.text
    assert 'data-metric="active-chats">1<' in response.text
    assert 'data-metric="active-advertisers">1<' in response.text
    assert 'data-metric="active-ads">1<' in response.text
    assert 'data-metric="published">1<' in response.text
    assert 'data-metric="errors">1<' in response.text
    assert 'data-metric="deleted">0<' in response.text
    await _close_panel_test_resources(client, engine)


@pytest.mark.asyncio
async def test_panel_factory_uses_configured_database_url(monkeypatch, tmp_path) -> None:
    app_module = __import__("telegram_ads.panel.application", fromlist=["build_panel_app"])
    database_module = __import__(
        "telegram_ads.storage.database",
        fromlist=["init_models"],
    )
    models_module = __import__(
        "telegram_ads.storage.models",
        fromlist=["Advertiser", "Chat", "Ad", "PublicationLog"],
    )

    database_url = f"sqlite+aiosqlite:///{tmp_path / 'panel.sqlite3'}"
    engine = create_async_engine(database_url)
    await database_module.init_models(engine)

    async_session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with async_session() as session:
        advertiser = models_module.Advertiser(name="Env Factory Advertiser")
        chat = models_module.Chat(title="Env Factory Chat", username="env_factory_chat")
        ad = models_module.Ad(text="Env factory ad", advertiser=advertiser)
        ad.chats.append(chat)
        session.add_all([advertiser, chat, ad])
        await session.flush()
        session.add(
            models_module.PublicationLog(
                ad_id=ad.id,
                advertiser_id=advertiser.id,
                chat_id=chat.id,
                telegram_message_id=123,
                status="published",
                pin_status="not_pinned",
            )
        )
        await session.commit()
    await engine.dispose()

    monkeypatch.setenv("DATABASE_URL", database_url)
    app = app_module.build_panel_app()
    client = _build_panel_client(app)

    response = await client.get("/")

    assert response.status_code == 200
    assert '<strong data-metric="active-chats">1</strong>' in response.text
    assert '<strong data-metric="active-advertisers">1</strong>' in response.text
    assert '<strong data-metric="active-ads">1</strong>' in response.text
    assert '<strong data-metric="published">1</strong>' in response.text
    await client.aclose()
    await app.state.panel_owned_engine.dispose()
