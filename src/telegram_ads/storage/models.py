"""ORM models for the TelegramADS project."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import BigInteger, Boolean, Column, Date, DateTime, ForeignKey, Integer, String, Table, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from telegram_ads.storage.base import Base, TimestampedMixin


ad_chat_link = Table(
    "ad_chat_link",
    Base.metadata,
    Column("ad_id", ForeignKey("ads.id", ondelete="CASCADE"), primary_key=True),
    Column("chat_id", ForeignKey("chats.id", ondelete="CASCADE"), primary_key=True),
)


class Chat(TimestampedMixin, Base):
    """Telegram chat configuration."""

    __tablename__ = "chats"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    invite_link: Mapped[str | None] = mapped_column(String(512), nullable=True)
    telegram_chat_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    ads: Mapped[list["Ad"]] = relationship(
        secondary=ad_chat_link,
        back_populates="chats",
    )


class Advertiser(TimestampedMixin, Base):
    """Advertiser entity."""

    __tablename__ = "advertisers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    telegram_username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    advertising_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Legacy advertiser-level pin fields are retained for existing databases only.
    pin_ad_id: Mapped[int | None] = mapped_column(
        ForeignKey("ads.id", ondelete="SET NULL"),
        nullable=True,
    )
    pin_interval_days: Mapped[int] = mapped_column(Integer, default=7)
    pin_duration_days: Mapped[int] = mapped_column(Integer, default=7)
    pin_unpin_mode: Mapped[str] = mapped_column(String(32), default="duration")

    ads: Mapped[list["Ad"]] = relationship(
        back_populates="advertiser",
        foreign_keys="Ad.advertiser_id",
    )
    pin_ad: Mapped["Ad | None"] = relationship(
        foreign_keys=[pin_ad_id],
        post_update=True,
    )
    publication_logs: Mapped[list["PublicationLog"]] = relationship(back_populates="advertiser")


class Ad(TimestampedMixin, Base):
    """Advertising message entity."""

    __tablename__ = "ads"

    id: Mapped[int] = mapped_column(primary_key=True)
    advertiser_id: Mapped[int] = mapped_column(ForeignKey("advertisers.id", ondelete="CASCADE"))
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    text: Mapped[str] = mapped_column(Text)
    media_type: Mapped[str] = mapped_column(String(50), default="text")
    media_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    parse_mode: Mapped[str | None] = mapped_column(String(32), default="HTML", nullable=True)
    location_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    location_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    weekly_limit: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False)
    pin_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    pin_duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pin_until_next: Mapped[bool] = mapped_column(Boolean, default=False)

    advertiser: Mapped["Advertiser"] = relationship(
        back_populates="ads",
        foreign_keys=[advertiser_id],
    )
    chats: Mapped[list["Chat"]] = relationship(
        secondary=ad_chat_link,
        back_populates="ads",
    )
    schedule_entries: Mapped[list["ScheduleEntry"]] = relationship(back_populates="ad")
    publication_logs: Mapped[list["PublicationLog"]] = relationship(back_populates="ad")


class ScheduleEntry(TimestampedMixin, Base):
    """Scheduled publication entry."""

    __tablename__ = "schedule_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    ad_id: Mapped[int] = mapped_column(ForeignKey("ads.id", ondelete="CASCADE"))
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recurrence_rule: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pin_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    plan_kind: Mapped[str] = mapped_column(String(32), default="publication")
    status: Mapped[str] = mapped_column(String(32), default="scheduled")
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    ad: Mapped["Ad"] = relationship(back_populates="schedule_entries")
    chat: Mapped["Chat"] = relationship()


class PublicationLog(Base):
    """Published message log entry."""

    __tablename__ = "publication_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    ad_id: Mapped[int] = mapped_column(ForeignKey("ads.id", ondelete="CASCADE"))
    advertiser_id: Mapped[int] = mapped_column(ForeignKey("advertisers.id", ondelete="CASCADE"))
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    telegram_message_ids: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="published")
    pin_status: Mapped[str] = mapped_column(String(32), default="not_pinned")
    pin_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pin_unpinned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    ad: Mapped["Ad"] = relationship(back_populates="publication_logs")
    advertiser: Mapped["Advertiser"] = relationship(back_populates="publication_logs")
    chat: Mapped["Chat"] = relationship()


class SystemSetting(TimestampedMixin, Base):
    """Key-value system settings."""

    __tablename__ = "system_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(255), unique=True)
    value: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
