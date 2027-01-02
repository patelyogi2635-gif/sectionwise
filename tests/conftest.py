import os

import pytest
from fakes import fake_db

READY = [
    {"name": "law_chunks_vector", "queryable": True},
    {"name": "law_chunks_text", "queryable": True},
]


def pytest_configure():
    os.environ.update(
        {
            "ADMIN_API_KEY": "test-admin-value",
            "MONGODB_URI": "mongodb://test-user:test-pass@localhost:1/",
            "VOYAGE_API_KEY": "test-voyage-value",
            "LLM_MODE": "fake",
        }
    )
    import config

    config.Settings.model_config["env_file"] = None


@pytest.fixture
def settings():
    import config

    config.get_settings.cache_clear()
    yield config.get_settings()
    config.get_settings.cache_clear()


@pytest.fixture
def db():
    return fake_db([dict(index) for index in READY])
