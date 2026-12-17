"""Texto del usuario -> consulta FTS5 segura (PLAN.md 7.4)."""
import re

_TERM = re.compile(r"[^\W_]+")  # secuencias de letras/dígitos (unicode), igual que el tokenizador unicode61


def build_fts_query(text: str) -> str | None:
    """«artista tema -live» -> `"artista"* AND "tema"* NOT "live"*`.

    Solo se conservan letras y dígitos (la puntuación separa términos): nunca rompe la sintaxis FTS5.
    Devuelve None si no hay ningún término positivo (FTS5 no admite una consulta solo con NOT).
    """
    inc, exc = [], []
    for raw in text.split():
        neg = raw.startswith("-")
        # «tema.mp3» -> «tema» y «mp3» (el tokenizador de FTS5 también parte por la puntuación)
        for term in _TERM.findall(raw):
            if len(term) >= 2:
                (exc if neg else inc).append(f'"{term}"*')
    if not inc:
        return None
    q = " AND ".join(inc)
    for e in exc:
        q += f" NOT {e}"
    return q
