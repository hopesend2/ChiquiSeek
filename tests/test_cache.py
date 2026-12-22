import hashlib
import itertools

import pytest

from tgshare.client.transfers.cache import FileCache, sha256_file


def make_cache(tmp_path, max_bytes=1000):
    ticks = itertools.count(1000)
    return FileCache(tmp_path / "cache", max_bytes, clock=lambda: float(next(ticks)))


async def put(cache, key, data: bytes):
    w = cache.begin_write(key, len(data))
    assert w is not None
    await w.write(data)
    assert await w.finish()


async def test_write_read_and_hash(tmp_path):
    c = make_cache(tmp_path)
    assert c.acquire("tg-d1") is None and c.sha256("tg-d1") is None
    await put(c, "tg-d1", b"hola mundo")
    with c.acquire("tg-d1") as lease:
        assert lease.path.read_bytes() == b"hola mundo"
    assert c.sha256("tg-d1") == hashlib.sha256(b"hola mundo").hexdigest()
    assert not list((tmp_path / "cache").glob("*.part"))


async def test_evicts_least_recently_used(tmp_path):
    c = make_cache(tmp_path, max_bytes=300 + 3 * 64)  # 3 archivos de 100 B + sus hashes caben; 4 no
    for k in ("tg-d1", "tg-d2", "tg-d3"):
        await put(c, k, b"x" * 100)
    c.acquire("tg-d1").release()  # d1 se usa ahora → d2 es el más antiguo
    await put(c, "tg-d4", b"x" * 100)
    assert c.acquire("tg-d2") is None
    for k in ("tg-d1", "tg-d3", "tg-d4"):
        assert c.acquire(k) is not None
    assert not (tmp_path / "cache" / "tg-d2.sha256").exists()  # el hash se va con el archivo
    assert c.total_size() <= c.max_bytes


async def test_never_evicts_file_being_read(tmp_path):
    c = make_cache(tmp_path, max_bytes=250)
    await put(c, "tg-d1", b"x" * 100)
    lease = c.acquire("tg-d1")
    await put(c, "tg-d2", b"x" * 100)
    await put(c, "tg-d3", b"x" * 100)  # habría que expulsar d1, que está en uso
    assert lease.path.exists()
    assert c.acquire("tg-d2") is None  # se expulsa el siguiente más antiguo
    lease.release()
    c.evict()
    assert c.total_size() <= 250 or c.acquire("tg-d1") is None


async def test_new_file_is_protected_from_its_own_eviction(tmp_path):
    c = make_cache(tmp_path, max_bytes=150)
    await put(c, "tg-d1", b"x" * 100)
    await put(c, "tg-d2", b"x" * 100)
    assert c.acquire("tg-d1") is None and c.acquire("tg-d2") is not None


async def test_too_big_for_cache_is_refused(tmp_path):
    c = make_cache(tmp_path, max_bytes=100)
    assert c.begin_write("tg-d1", 101) is None


async def test_single_writer_per_key(tmp_path):
    c = make_cache(tmp_path)
    w = c.begin_write("tg-d1", 10)
    assert w is not None and c.begin_write("tg-d1", 10) is None
    w.abort()
    w.abort()  # idempotente
    w2 = c.begin_write("tg-d1", 10)
    assert w2 is not None and c.acquire("tg-d1") is None
    w2.abort()


async def test_abort_and_wrong_size_leave_nothing(tmp_path):
    c = make_cache(tmp_path)
    w = c.begin_write("tg-d1", 10)
    await w.write(b"12345")
    w.abort()
    w = c.begin_write("tg-d2", 10)
    await w.write(b"12345")
    assert not await w.finish()  # tamaño distinto del esperado
    assert list((tmp_path / "cache").iterdir()) == []


async def test_already_cached_not_rewritten(tmp_path):
    c = make_cache(tmp_path)
    await put(c, "tg-d1", b"abc")
    assert c.begin_write("tg-d1", 3) is None


async def test_cleanup_on_startup(tmp_path):
    c = make_cache(tmp_path, max_bytes=1000)
    for k in ("tg-d1", "tg-d2", "tg-d3"):
        await put(c, k, b"x" * 100)  # 3 x (100 + 64 de hash) = 492 B
    (tmp_path / "cache" / "tg-d9.part").write_bytes(b"resto")
    (tmp_path / "cache" / "tg-d8.sha256").write_text("huérfano")
    c2 = FileCache(tmp_path / "cache", 350)  # «reinicio» con un límite menor
    c2.cleanup()
    names = {p.name for p in (tmp_path / "cache").iterdir()}
    assert "tg-d9.part" not in names and "tg-d8.sha256" not in names
    assert c2.total_size() <= 350
    assert sorted(n for n in names if not n.endswith(".sha256")) == ["tg-d2", "tg-d3"]  # cae el más antiguo


@pytest.mark.parametrize("bad", ["../x", "tg-d1/../../x", "tg-x1", "", "tg-d", "x"])
def test_bad_keys_rejected(tmp_path, bad):
    c = make_cache(tmp_path)
    with pytest.raises(ValueError):
        c.acquire(bad)


async def test_discard(tmp_path):
    c = make_cache(tmp_path)
    await put(c, "tg-d1", b"abc")
    lease = c.acquire("tg-d1")
    assert not c.discard("tg-d1")
    lease.release()
    assert c.discard("tg-d1") and c.acquire("tg-d1") is None


def test_sha256_file(tmp_path):
    p = tmp_path / "f"
    p.write_bytes(b"a" * 3_000_000)
    assert sha256_file(p) == hashlib.sha256(b"a" * 3_000_000).hexdigest()


def _real_total(tmp_path):
    import os
    return sum(e.stat().st_size for e in os.scandir(tmp_path / "cache")
               if e.is_file() and not e.name.endswith(".part"))


async def test_in_memory_total_matches_disk(tmp_path):
    c = make_cache(tmp_path, max_bytes=500)
    assert c.total_size() == 0  # fija el total en memoria antes de escribir
    for i in range(1, 8):
        await put(c, f"tg-d{i}", b"x" * 100)
        assert c.total_size() == _real_total(tmp_path)
    assert c.discard("tg-d7")
    assert c.total_size() == _real_total(tmp_path)
    assert c.total_size() <= c.max_bytes


async def test_part_files_do_not_count(tmp_path):
    c = make_cache(tmp_path)
    w = c.begin_write("tg-d1", 100)
    await w.write(b"x" * 50)
    assert c.total_size() == 0
    w.abort()


async def test_lease_protects_entry_in_threaded_eviction(tmp_path):
    c = make_cache(tmp_path, max_bytes=250)
    await put(c, "tg-d1", b"x" * 100)
    lease = c.acquire("tg-d1")
    for k in ("tg-d2", "tg-d3", "tg-d4"):
        await put(c, k, b"x" * 100)
    assert await c.evict_async() >= 0
    assert lease.path.exists()
    assert c.total_size() == _real_total(tmp_path)
    lease.release()
