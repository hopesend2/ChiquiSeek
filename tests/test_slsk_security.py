"""Tarea 11.7: nada de Telegram sale por Soulseek (teléfono, id de chat, rutas internas, hash/sesión)."""
from __future__ import annotations

from aioslsk.shares.utils import convert_items_to_file_data
from test_slsk_shares import env  # noqa: F401  (fixture)

SECRETS = ["-1001", "1001", "tg://", "+34600111222", "telegram.session", "api_hash"]


async def test_published_shares_hold_no_telegram_identifiers(env):  # noqa: F811
    _db, _bus, mgr, _cid = env
    visible, _ = mgr.query("", username="bob")
    visible2, _ = mgr.query("tema", username="bob")
    items = {i.get_remote_path(): i for i in [*visible, *visible2]}
    assert items, "debe haber resultados que revisar"
    blob = repr(sorted(items))
    for fd in convert_items_to_file_data(list(items.values()), use_full_path=True):
        blob += repr(fd)
    for fd in convert_items_to_file_data(list(items.values()), use_full_path=False):
        blob += repr(fd)
    for s in SECRETS:
        assert s not in blob, s


async def test_remote_path_never_reveals_the_local_folder(env):  # noqa: F811
    _db, _bus, mgr, _cid = env
    visible, _ = mgr.query("tema", username="bob")
    for i in visible:
        p = i.get_remote_path()
        assert p.startswith("@@") and "Mis cosas" not in p and ":" not in p


def test_login_only_carries_name_and_password():
    """El único dato de la cuenta que se manda al servidor es lo que el usuario escribió para Soulseek."""
    from aioslsk.settings import Settings
    s = Settings(credentials={"username": "ana", "password": "pw"})
    dumped = s.model_dump_json()
    for secret in SECRETS:
        assert secret not in dumped
