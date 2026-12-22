"""Fase 7: migración de grupo a supergrupo y reintentos de Telegram."""
from __future__ import annotations

import asyncio

import pytest
from support import CHAT

from tgshare.client.config import Config, Paths
from tgshare.client.core import App
from tgshare.client.db import Database
from tgshare.client.events import SharesChanged, TelegramStatus
from tgshare.client.shares.indexer import Indexer
from tgshare.client.telegram.fake_source import FakeTelegramSource, make_file
from tgshare.client.telegram.source import FloodWait, SessionInvalid, TelegramUnavailable, TgChat

OLD = TgChat(-500, "Familia", "group", False, 4, migrated_to=-1009)
NEW = TgChat(-1009, "Familia", "supergroup", False, 4)


async def test_migracion_traslada_lo_compartido(tmp_path):
    db = await Database.open(tmp_path / "t.db")
    try:
        src = FakeTelegramSource([OLD.__class__(-500, "Familia", "group", False, 4)], [], authorized=True)
        await src.connect()
        ix = Indexer(db, src)
        await ix.refresh_chats()
        await db.set_shared(-500, True, alias="Fotos fam", types=["photo", "video"])
        # Telegram migra el grupo: aparece el supergrupo y el viejo apunta a él
        src.chats = [OLD, NEW]
        src.files[(-1009, 1)] = make_file(-1009, 1, "photo", name="a.jpg", size=10)
        await ix.refresh_chats()
        old, new = await db.get_chat(-500), await db.get_chat(-1009)
        assert not old["shared"] and new["shared"]
        assert new["alias"] == "Fotos fam" and new["types"] == "photo,video"
        await ix.index_all()
        assert await db.count_files(-1009) == 1
        # idempotente: otra pasada no vuelve a mover nada
        await db.set_shared(-1009, False)
        await ix.refresh_chats()
        assert not (await db.get_chat(-1009))["shared"]
    finally:
        await db.close()


async def test_migracion_ignora_protegido_o_no_compartido(tmp_path):
    db = await Database.open(tmp_path / "t.db")
    try:
        src = FakeTelegramSource([OLD, NEW], [], authorized=True)
        await src.connect()
        ix = Indexer(db, src)
        bus_events = []
        ix.bus.subscribe(SharesChanged, bus_events.append)
        await ix.refresh_chats()  # el viejo no estaba compartido
        assert not (await db.get_chat(-1009))["shared"] and not bus_events
    finally:
        await db.close()


async def test_telegram_reintenta_hasta_conectar(tmp_path):
    src = FakeTelegramSource([CHAT], [], authorized=True)
    src.available = False
    app = App(Paths(tmp_path / "a"), Config(api_id=1, api_hash="h"), lambda *_: src, tg_retry=(0.05, 0.1))
    states: list[str] = []
    app.bus.subscribe(TelegramStatus, lambda e: states.append(e.state))
    await app.start()
    try:
        assert app.tg_state == "offline"
        src.available = True
        for _ in range(100):
            if app.tg_state == "connected":
                break
            await asyncio.sleep(0.05)
        assert app.tg_state == "connected" and states[0] == "offline"
    finally:
        await app.stop()


async def _app_con_error(tmp_path, error, retry=(0.02, 0.05)):
    src = FakeTelegramSource([CHAT], [], authorized=True)
    src.connect_error = error
    app = App(Paths(tmp_path / "a"), Config(api_id=1, api_hash="h"), lambda *_: src, tg_retry=retry)
    return app, src


async def test_sesion_invalida_pide_iniciar_sesion_sin_tumbar_el_arranque(tmp_path):
    app, _src = await _app_con_error(tmp_path, SessionInvalid("AuthKeyUnregisteredError"))
    await app.start()  # no lanza
    try:
        assert app.tg_state == "need_login"
        assert app._retry_task is None  # no tiene sentido reintentar con una sesión muerta
    finally:
        await app.stop()


async def test_error_inesperado_deja_offline_y_se_recupera(tmp_path):
    app, src = await _app_con_error(tmp_path, RuntimeError("boom"))
    await app.start()  # no lanza
    try:
        assert app.tg_state == "offline"
        assert app._retry_task is not None and not app._retry_task.done()
        src.connect_error = None
        for _ in range(100):
            if app.tg_state == "connected":
                break
            await asyncio.sleep(0.05)
        assert app.tg_state == "connected"
    finally:
        await app.stop()


async def test_floodwait_al_conectar_queda_offline_con_el_motivo(tmp_path):
    app, _src = await _app_con_error(tmp_path, FloodWait(1))
    states: list[TelegramStatus] = []
    app.bus.subscribe(TelegramStatus, states.append)
    await app.start()
    try:
        assert app.tg_state == "offline"
        assert "esperar" in (states[-1].reason or "")
    finally:
        await app.stop()


async def test_el_bucle_de_reintento_sobrevive_a_un_error_inesperado(tmp_path):
    app, src = await _app_con_error(tmp_path, TelegramUnavailable("sin red"))
    await app.start()
    try:
        assert app.tg_state == "offline"
        src.connect_error = RuntimeError("fallo raro")  # a partir de ahora el error no es el esperado
        await asyncio.sleep(0.15)
        assert app._retry_task is not None and not app._retry_task.done()
        src.connect_error = None
        for _ in range(100):
            if app.tg_state == "connected":
                break
            await asyncio.sleep(0.05)
        assert app.tg_state == "connected"
    finally:
        await app.stop()


@pytest.mark.parametrize(("lang", "text"), [
    ("es", "sesión caducada o revocada"), ("en", "session expired or revoked")])
async def test_motivo_de_sesion_invalida_sale_en_el_idioma_activo(tmp_path, lang, text):
    from tgshare.common.i18n import set_language

    set_language(lang)
    app, _src = await _app_con_error(tmp_path, SessionInvalid("AuthKeyUnregisteredError"))
    reasons: list = []
    app.bus.subscribe(TelegramStatus, lambda e: reasons.append(e.reason))
    await app.start()
    try:
        assert text in reasons
    finally:
        await app.stop()
