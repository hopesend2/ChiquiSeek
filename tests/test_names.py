import pytest

from tgshare.common.names import MAX_NAME, confine, safe_dirname, safe_filename


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("../../evil", "archivo.evil"),
        ("a:b", "ab"),
        ('a<b>c"d|e?f*g', "abcdefg"),
        ("hola\x00\x1f.txt", "hola.txt"),
        ("fin.", "fin"),
        ("fin  ", "fin"),
        ("normal.mp3", "normal.mp3"),
        ("Canción ñ.mp3", "Canción ñ.mp3"),
    ],
)
def test_safe_filename_basic(raw, expected):
    assert safe_filename(raw) == expected


@pytest.mark.parametrize("raw", ["CON", "CON.txt", "con.tar.gz", "nul", "COM1", "LPT9.log", "Aux.x"])
def test_reserved_windows_names(raw):
    out = safe_filename(raw)
    assert out.startswith("_") and out.endswith(raw[len(raw.split(".")[0]) :])


@pytest.mark.parametrize("raw", [None, "", ".", "..", "   ", "...", "///"])
def test_degenerate_names_use_fallback(raw):
    assert safe_filename(raw, fallback="x") == "x"
    assert safe_dirname(raw, fallback="d") == "d"


def test_length_keeps_extension():
    out = safe_filename("a" * 400 + ".flac")
    assert len(out) <= MAX_NAME and out.endswith(".flac")


def test_confine_inside(tmp_path):
    p = confine(tmp_path, "Música", "Audio", "tema.mp3")
    assert p.is_relative_to(tmp_path.resolve())
    assert p.name == "tema.mp3" and p.parent.name == "Audio"


@pytest.mark.parametrize("evil", ["../../evil", "..\\..\\evil", "C:\\Windows\\x", "/etc/passwd", ".."])
def test_confine_blocks_traversal(tmp_path, evil):
    base = tmp_path / "dl"
    for parts in [(evil, "f.txt"), ("ok", evil)]:
        p = confine(base, *parts)
        assert p.is_relative_to(base.resolve())
