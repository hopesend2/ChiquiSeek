import pytest

from tgshare.client.search_query import build_fts_query


@pytest.mark.parametrize(
    "text,expected",
    [
        ("artista tema -live", '"artista"* AND "tema"* NOT "live"*'),
        ("cancion", '"cancion"*'),
        ('"foo', '"foo"*'),
        ('foo" OR "bar', '"foo"* AND "OR"* AND "bar"*'),  # operadores neutralizados
        ("a b", None),  # términos de <2 caracteres
        ("-live", None),  # solo exclusión
        ("", None),
        ("  ñandú  ", '"ñandú"*'),
        ("rock -a -live", '"rock"* NOT "live"*'),
        ("*** ()", None),
        ("tema.mp3", '"tema"* AND "mp3"*'),
        ("artista_tema", '"artista"* AND "tema"*'),
        ("-live.version", None),
        ("rock -live.version", '"rock"* NOT "live"* NOT "version"*'),
    ],
)
def test_build_fts_query(text, expected):
    assert build_fts_query(text) == expected
