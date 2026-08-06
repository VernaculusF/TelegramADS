import importlib
import logging


def test_runtime_context_binds_settings_and_logger() -> None:
    main_module = importlib.import_module("telegram_ads.main")
    context = main_module.build_runtime_context()

    assert context.settings.app_timezone == "UTC"
    assert isinstance(context.logger, logging.Logger)
    assert context.logger.name == "telegram_ads"
