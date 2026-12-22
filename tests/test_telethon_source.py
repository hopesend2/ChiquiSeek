"""Lógica pura de TelethonSource (sin red): conversión de mensajes y alineado de offsets."""
import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace as NS

import pytest
from telethon import errors

from tgshare.client.telegram.source import FloodWait, SessionInvalid, TelegramUnavailable
from tgshare.client.telegram.telethon_source import (
    REQ,
    TelethonSource,
    _translate,
    chat_kind,
    drop_prefix,
    to_tgfile,
)

DATE = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def msg(**kw):
    base = dict(
        id=42, chat_id=-1001, date=DATE, media=object(), voice=None, video_note=None, sticker=None,
        gif=None, photo=None, document=NS(id=555), audio=None, video=None,
        file=NS(name="a:b.pdf", ext=".pdf", size=1234, mime_type="application/pdf", duration=None,
                width=None, height=None, performer=None, title=None),
    )
    base.update(kw)
    return NS(**base)


def test_document():
    f = to_tgfile(msg())
    assert (f.kind, f.key, f.name, f.size, f.mime, f.chat_id, f.msg_id) == (
        "document", "tg-d555", "ab.pdf", 1234, "application/pdf", -1001, 42)
    assert f.date == DATE.isoformat()


def test_audio_video_photo_kinds():
    assert to_tgfile(msg(audio=object())).kind == "audio"
    assert to_tgfile(msg(video=object())).kind == "video"
    photo_file = NS(name=None, ext=".jpg", size=50, mime_type="image/jpeg", duration=None,
                    width=10, height=20, performer=None, title=None)
    p = to_tgfile(msg(photo=NS(id=9), document=None, file=photo_file))
    assert (p.kind, p.key, p.name, p.width, p.height) == ("photo", "tg-p9", "photo_42.jpg", 10, 20)


def test_audio_metadata_and_missing_name():
    f = to_tgfile(msg(audio=object(), file=NS(name=None, ext=".mp3", size=9, mime_type="audio/mpeg",
                  duration=221, width=None, height=None, performer="Artista", title="Tema")))
    assert (f.name, f.duration, f.performer, f.title) == ("audio_42.mp3", 221, "Artista", "Tema")


@pytest.mark.parametrize("field", ["voice", "video_note", "sticker", "gif"])
def test_discarded_kinds(field):
    assert to_tgfile(msg(**{field: object()})) is None


def test_no_media_or_webpage():
    assert to_tgfile(msg(media=None)) is None
    assert to_tgfile(msg(document=None)) is None  # vista previa de enlace
    assert to_tgfile(msg(file=None)) is None
    assert to_tgfile(None) is None


def test_chat_id_override():
    assert to_tgfile(msg(), chat_id=-5).chat_id == -5


def test_chat_kind():
    assert chat_kind(NS(broadcast=True, megagroup=False)) == "channel"
    assert chat_kind(NS(broadcast=False, megagroup=True)) == "supergroup"
    assert chat_kind(NS()) == "group"


async def _chunks(data: bytes, size: int):
    for i in range(0, len(data), size):
        yield data[i : i + size]


@pytest.mark.parametrize("skip", [0, 1, 99, 100, 101, 250])
async def test_drop_prefix(skip):
    data = bytes(range(256)) * 2
    out = b"".join([c async for c in drop_prefix(_chunks(data, 100), skip)])
    assert out == data[skip:]


def test_req_is_512k():
    assert REQ == 512 * 1024


# ───────────── open_stream: reintentos ante errores de Telegram ─────────────
def _source_with(plan, monkeypatch):
    """TelethonSource sin cliente real: `plan` = lista de acciones, una por apertura del flujo.
    Cada acción es (bytes a entregar, excepción a lanzar después o None). Devuelve (source, offsets)."""
    src = TelethonSource.__new__(TelethonSource)
    offsets: list[int] = []
    steps = iter(plan)

    async def fake_once(_chat, _msg, offset):
        offsets.append(offset)
        data, exc = next(steps)
        if data:
            yield data
        if exc is not None:
            raise exc

    src._stream_once = fake_once

    async def no_sleep(_s):
        pass

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    return src, offsets


async def _read_all(src):
    return b"".join([c async for c in src.open_stream(1, 2, 0)])


async def test_floodwait_corto_se_espera_y_se_reabre_donde_se_quedo(monkeypatch):
    src, offsets = _source_with([(b"ab", FloodWait(1)), (b"cd", None)], monkeypatch)
    assert await _read_all(src) == b"abcd"
    assert offsets == [0, 2]


async def test_floodwait_largo_se_propaga(monkeypatch):
    src, offsets = _source_with([(b"ab", FloodWait(120)), (b"cd", None)], monkeypatch)
    with pytest.raises(FloodWait) as ei:
        await _read_all(src)
    assert ei.value.seconds == 120 and offsets == [0]


async def test_floodwait_repetido_acaba_propagando(monkeypatch):
    src, _ = _source_with([(b"", FloodWait(1))] * 10, monkeypatch)
    with pytest.raises(FloodWait):
        await _read_all(src)


async def test_referencia_de_archivo_caducada_se_reintenta(monkeypatch):
    exc = errors.FileReferenceExpiredError(request=None)
    src, offsets = _source_with([(b"ab", exc), (b"cd", None)], monkeypatch)
    assert await _read_all(src) == b"abcd"
    assert offsets == [0, 2]


async def test_sin_progreso_se_rinde_como_telegram_no_disponible(monkeypatch):
    src, _ = _source_with([(b"", OSError("caída"))] * 10, monkeypatch)
    with pytest.raises(TelegramUnavailable):
        await _read_all(src)


def _flood(seconds):
    e = errors.FloodWaitError(request=None, capture=seconds)
    assert e.seconds == seconds
    return e


async def test_stream_once_traduce_floodwait_al_pedir_el_mensaje():
    src = TelethonSource.__new__(TelethonSource)

    async def get_messages(*_a, **_k):
        raise _flood(7)

    src.client = NS(get_messages=get_messages)
    with pytest.raises(FloodWait) as ei:
        async for _ in src._stream_once(1, 2, 0):
            pass
    assert ei.value.seconds == 7


async def test_stream_once_traduce_floodwait_a_mitad_de_la_descarga():
    src = TelethonSource.__new__(TelethonSource)

    async def get_messages(*_a, **_k):
        return NS(media=object())

    async def iter_download(*_a, **_k):
        yield b"x" * 10
        raise _flood(9)

    src.client = NS(get_messages=get_messages, iter_download=iter_download)
    got = []
    with pytest.raises(FloodWait) as ei:
        async for c in src._stream_once(1, 2, 0):
            got.append(c)
    assert ei.value.seconds == 9 and got == [b"x" * 10]


@pytest.mark.parametrize("exc, expected", [
    (errors.AuthKeyUnregisteredError(request=None), SessionInvalid),
    (errors.SessionRevokedError(request=None), SessionInvalid),
    (errors.UserDeactivatedError(request=None), SessionInvalid),
    (errors.FloodWaitError(request=None, capture=5), FloodWait),
    (errors.RPCError(request=None, message="X", code=500), TelegramUnavailable),
    (TimeoutError("lento"), TelegramUnavailable),
    (ConnectionResetError("cortado"), TelegramUnavailable),
])
def test_translate_convierte_errores_de_telethon(exc, expected):
    with pytest.raises(expected), _translate():
        raise exc


def test_translate_no_toca_lo_que_no_conoce():
    with pytest.raises(ValueError), _translate():
        raise ValueError("bug nuestro")
