import asyncio
from datetime import timedelta

from tgshare.client.net.upnp import UpnpMapper


class FakeGateway:
    def __init__(self, reject_leases=False, fail_delete=False):
        self.mappings: dict[int, tuple[str, timedelta]] = {}
        self.adds: list[tuple[int, str, timedelta]] = []
        self.deleted: list[int] = []
        self.reject_leases, self.fail_delete = reject_leases, fail_delete

    async def add_mapping(self, port, lan_ip, lease):
        self.adds.append((port, lan_ip, lease))
        if self.reject_leases and lease:
            raise RuntimeError("OnlyPermanentLeasesSupported")
        self.mappings[port] = (lan_ip, lease)

    async def delete_mapping(self, port):
        if self.fail_delete:
            raise RuntimeError("router no responde")
        self.deleted.append(port)
        self.mappings.pop(port, None)

    async def external_ip(self):
        return "203.0.113.7"


def mapper(gw, port=4000, **kw):
    async def find():
        return gw

    return UpnpMapper(port, find_gateway=find, lan_ip=lambda: "192.168.1.20", **kw)


async def test_opens_and_closes_the_mapping():
    gw, seen = FakeGateway(), []
    m = mapper(gw, on_status=seen.append)
    assert await m.open() == "upnp" and m.external_ip == "203.0.113.7"
    assert gw.mappings == {4000: ("192.168.1.20", timedelta(hours=1))}
    await m.close()
    assert gw.deleted == [4000] and not gw.mappings
    assert seen == ["upnp"]


async def test_falls_back_to_permanent_lease():
    gw = FakeGateway(reject_leases=True)
    m = mapper(gw)
    assert await m.open() == "upnp"
    assert [a[2] for a in gw.adds] == [timedelta(hours=1), timedelta(0)]
    await m.close()


async def test_no_gateway_is_not_an_error():
    async def nothing():
        return None

    m = UpnpMapper(4000, find_gateway=nothing, lan_ip=lambda: "192.168.1.20")
    assert await m.open() == "failed"
    await m.close()  # no hace nada ni lanza


async def test_discovery_error_and_timeout_are_swallowed():
    async def boom():
        raise OSError("sin red")

    assert await UpnpMapper(4000, find_gateway=boom).open() == "failed"

    async def slow():
        await asyncio.sleep(60)

    m = UpnpMapper(4000, find_gateway=slow)
    import tgshare.client.net.upnp as mod

    old, mod.SEARCH_TIMEOUT = mod.SEARCH_TIMEOUT, -9.9  # fuerza que wait_for caduque al instante
    try:
        assert await m.open() == "failed"
    finally:
        mod.SEARCH_TIMEOUT = old


async def test_disabled_and_no_listener():
    gw = FakeGateway()
    assert await mapper(gw, enabled=False).open() == "disabled"
    assert await mapper(gw, port=0).open() == "no_listener"
    assert gw.adds == []


async def test_close_survives_a_router_that_does_not_answer():
    m = mapper(FakeGateway(fail_delete=True))
    await m.open()
    await m.close()  # no lanza
    assert m.status == "failed"


async def test_mapping_is_renewed_before_it_expires():
    gw = FakeGateway()
    m = mapper(gw, lease=timedelta(seconds=0.2))
    await m.open()
    await asyncio.sleep(0.45)  # renueva cada lease/2 = 0.1 s
    assert len(gw.adds) >= 3
    await m.close()
    n = len(gw.adds)
    await asyncio.sleep(0.25)
    assert len(gw.adds) == n  # y al cerrar deja de renovar
