import importlib


def test_package_exposes_version() -> None:
    module = importlib.import_module("telegram_ads")

    assert module.__version__ == "0.1.0"


def test_settings_use_documented_defaults() -> None:
    settings_module = importlib.import_module("telegram_ads.config.settings")
    settings = settings_module.Settings()

    assert settings.app_timezone == "UTC"
    assert settings.app_env == "development"


def test_runtime_summary_mentions_environment_and_timezone() -> None:
    main_module = importlib.import_module("telegram_ads.main")
    summary = main_module.build_runtime_summary()

    assert "development" in summary
    assert "UTC" in summary
