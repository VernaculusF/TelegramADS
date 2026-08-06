import importlib
import logging


def test_core_modules_are_importable() -> None:
    package_names = [
        "telegram_ads.bot",
        "telegram_ads.core",
        "telegram_ads.panel",
        "telegram_ads.scheduler",
        "telegram_ads.storage",
        "telegram_ads.config.logging",
        "telegram_ads.utils",
    ]

    for package_name in package_names:
        module = importlib.import_module(package_name)
        assert module is not None


def test_settings_provide_bootstrap_fields() -> None:
    settings_module = importlib.import_module("telegram_ads.config.settings")
    settings = settings_module.Settings()

    assert settings.app_env == "development"
    assert settings.app_timezone == "UTC"
    assert settings.web_host == "127.0.0.1"
    assert settings.web_port == 8000


def test_logging_configuration_returns_named_logger() -> None:
    logging_module = importlib.import_module("telegram_ads.config.logging")
    logger = logging_module.configure_logging()

    assert isinstance(logger, logging.Logger)
    assert logger.name == "telegram_ads"
