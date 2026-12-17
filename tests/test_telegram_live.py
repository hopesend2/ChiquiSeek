"""Prueba con cuenta real. Se salta salvo `pytest -m telegram` con TGSHARE_API_ID/HASH y sesión ya iniciada
(`tgshare tg-login`) en el data dir por defecto."""
import os

import pytest

from tgshare.client.config import Paths, load_config

pytestmark = pytest.mark.telegram


async def test_list_chats_real():
    from tgshare.client.telegram.telethon_source import TelethonSource

    paths = Paths()
    cfg = load_config(paths)
    api_id = int(os.environ.get("TGSHARE_API_ID") or cfg.api_id or 0)
    api_hash = os.environ.get("TGSHARE_API_HASH") or cfg.api_hash
    if not (api_id and api_hash and paths.session.with_suffix(".session").exists()):
        pytest.skip("sin credenciales/sesión de Telegram")
    src = TelethonSource(paths.session, api_id, api_hash)
    await src.connect()
    try:
        assert await src.is_authorized()
        chats = await src.list_chats()
        assert all(c.kind in ("group", "supergroup", "channel") for c in chats)
        assert all(c.chat_id != 0 for c in chats)
    finally:
        await src.disconnect()
