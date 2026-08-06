# TelegramADS

TelegramADS schedules and publishes advertising messages to Telegram chats. It combines a Telegram bot, a web administration panel, automated pin and unpin workflows, publication history, and statistics.

## Features

- Telegram chat discovery and management through an aiogram bot
- Advertiser, advertisement, and weekly schedule management
- Text, media, location, and formatted-message publication
- Automatic publication scheduling with APScheduler
- Configurable message pinning, delayed unpinning, and removal workflows
- Telethon user-session authorization for operations unavailable to bots
- Web administration panel built with FastAPI and Jinja2
- Publication journal, filtering, and aggregate statistics
- Async PostgreSQL and SQLite support through SQLAlchemy

## Stack

- Python 3.11+
- aiogram
- FastAPI
- Jinja2
- SQLAlchemy
- Alembic
- APScheduler
- Telethon
- PostgreSQL or SQLite

## Quick start

Create a virtual environment and install the project:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[dev]'
```

Create the local configuration and replace the placeholder values:

```bash
cp .env.example .env
```

Set `BOT_TOKEN`, `ADMIN_CHAT_ID`, and `DATABASE_URL`. Set `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`, and `TELEGRAM_USER_SESSION` when Telethon-based user authorization is required.

The application initializes and updates its SQLAlchemy schema at runtime. Start the bot and scheduler:

```bash
python -m telegram_ads.bot
```

Start the web panel in a separate process:

```bash
uvicorn telegram_ads.panel.application:build_panel_app --factory --host 127.0.0.1 --port 8000
```

Run the checks:

```bash
python -m pytest -q
python -m ruff check src tests
```

## Project structure

```text
src/telegram_ads/
  bot/          Telegram bot, handlers, polling, and Telegram gateway
  config/       Environment settings and logging
  core/         Publication, pinning, removal, and authorization services
  dev/          Local development data helpers
  panel/        FastAPI application, templates, and static assets
  scheduler/    Schedule planning and execution
  storage/      SQLAlchemy models, database setup, and repositories
tests/          Automated test suite
scripts/        Development utilities
```

## License

MIT
