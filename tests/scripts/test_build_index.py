from argparse import Namespace

import httpx
import pytest

from scripts import build_index


def options(**changes):
    values = {"variant": None, "contexts": False, "delete_variant": None, "limit": 20}
    return Namespace(**(values | changes))


@pytest.mark.parametrize("action", [{"variant": "prefix"}, {"contexts": True}])
async def test_fake_mode_saves_nothing(settings, db, capsys, action):
    async with httpx.AsyncClient() as http:
        assert await build_index.build(options(**action), settings, db, http) == 1
    assert "LLM_MODE=live" in capsys.readouterr().out
    assert db.law_chunks.documents == []


async def test_delete_variant(settings, db, capsys):
    db.law_chunks.documents += [{"variant": "context"}, {"variant": "prefix"}]
    async with httpx.AsyncClient() as http:
        assert await build_index.build(options(delete_variant="prefix"), settings, db, http) == 1
        assert len(db.law_chunks.documents) == 2
        assert await build_index.build(options(delete_variant="context"), settings, db, http) == 0
    assert db.law_chunks.documents == [{"variant": "prefix"}]
