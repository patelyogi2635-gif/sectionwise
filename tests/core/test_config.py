import pytest

import config


def test_missing_setting_is_named(monkeypatch):
    monkeypatch.delenv("MONGODB_URI")
    monkeypatch.setenv("VOYAGE_API_KEY", "")
    config.get_settings.cache_clear()
    with pytest.raises(RuntimeError) as caught:
        config.get_settings()
    assert "MONGODB_URI" in str(caught.value)
    assert "VOYAGE_API_KEY" in str(caught.value)
    assert "ADMIN_API_KEY" not in str(caught.value)


def test_invalid_value_is_named_but_not_shown(monkeypatch):
    monkeypatch.setenv("VOYAGE_RPM", "private-value")
    config.get_settings.cache_clear()
    with pytest.raises(RuntimeError) as caught:
        config.get_settings()
    assert "VOYAGE_RPM" in str(caught.value)
    assert "private-value" not in str(caught.value)


def test_optional_keys_may_be_missing(settings):
    assert settings.groq_api_key is None
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY is not set"):
        config.require_secret(settings.gemini_api_key, "GEMINI_API_KEY")


def test_settings_are_read_once(settings):
    assert config.get_settings() is settings


def test_every_name_in_the_example_file_is_a_setting():
    with open(".env.example", encoding="utf-8") as file:
        names = {line.split("=")[0].lower() for line in file if "=" in line}
    assert names == set(config.Settings.model_fields)


def test_origins_are_split(settings):
    changed = settings.model_copy(update={"allowed_origins": "http://a.test, http://b.test,"})
    assert config.origin_list(changed) == ["http://a.test", "http://b.test"]
