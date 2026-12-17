"""Lógica pura de TelethonSource (sin red): conversión de mensajes y alineado de offsets."""
from datetime import UTC, datetime
from types import SimpleNamespace as NS

import pytest

from tgshare.client.telegram.telethon_source import REQ, chat_kind, drop_prefix, to_tgfile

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
