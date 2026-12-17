"""Abrir el puerto de escucha en el router con UPnP/IGD (PLAN.md 5.4).

Si falla no pasa nada: quedan la conexión inversa y el relay. El estado se muestra en la barra de estado:
  upnp         → puerto mapeado en el router (alcanzable desde Internet salvo CGNAT)
  failed       → no hay IGD o el router rechazó el mapeo (inversa/relay)
  disabled     → UPnP desactivado en los ajustes
  no_listener  → no hay puerto de escucha
No se puede comprobar desde dentro que el puerto sea realmente alcanzable, así que no se afirma «abierto: sí».
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Protocol

log = logging.getLogger(__name__)

IGD_TARGET = "urn:schemas-upnp-org:device:InternetGatewayDevice:1"
DESCRIPTION = "tgshare"
LEASE = timedelta(hours=1)  # algunos routers solo admiten 0 (permanente): se prueba y se cae a eso
SEARCH_TIMEOUT = 4


class Gateway(Protocol):
    async def add_mapping(self, port: int, lan_ip: str, lease: timedelta) -> None: ...
    async def delete_mapping(self, port: int) -> None: ...
    async def external_ip(self) -> str | None: ...


def local_ip() -> str:
    """IP de la interfaz que saldría a Internet (no envía nada)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class IgdGateway:
    """Pasarela real (async-upnp-client)."""

    def __init__(self, igd) -> None:
        self.igd = igd

    @classmethod
    async def discover(cls, timeout: int = SEARCH_TIMEOUT) -> IgdGateway | None:  # noqa: ASYNC109
        from async_upnp_client.aiohttp import AiohttpRequester
        from async_upnp_client.client_factory import UpnpFactory
        from async_upnp_client.profiles.igd import IgdDevice
        from async_upnp_client.search import async_search

        locations: list[str] = []

        async def on_response(headers) -> None:
            loc = headers.get("location") or headers.get("LOCATION")
            if loc and loc not in locations:
                locations.append(loc)

        await async_search(on_response, timeout=timeout, search_target=IGD_TARGET)
        factory = UpnpFactory(AiohttpRequester(timeout=timeout))
        for loc in locations:
            try:
                device = await factory.async_create_device(loc)
                return cls(IgdDevice(device, None))
            except Exception as e:  # dispositivo raro o mal descrito: probar el siguiente
                log.debug("IGD %s no utilizable: %s", loc, e)
        return None

    async def add_mapping(self, port: int, lan_ip: str, lease: timedelta) -> None:
        await self.igd.async_add_port_mapping(
            remote_host=ipaddress.IPv4Address("0.0.0.0"), external_port=port, protocol="TCP",
            internal_port=port, internal_client=ipaddress.IPv4Address(lan_ip), enabled=True,
            description=DESCRIPTION, lease_duration=lease,
        )

    async def delete_mapping(self, port: int) -> None:
        await self.igd.async_delete_port_mapping(
            remote_host=ipaddress.IPv4Address("0.0.0.0"), external_port=port, protocol="TCP"
        )

    async def external_ip(self) -> str | None:
        return await self.igd.async_get_external_ip_address()


class UpnpMapper:
    def __init__(
        self,
        port: int,
        *,
        enabled: bool = True,
        find_gateway: Callable[[], Awaitable[Gateway | None]] = IgdGateway.discover,
        lan_ip: Callable[[], str] = local_ip,
        on_status: Callable[[str], None] | None = None,
        lease: timedelta = LEASE,
    ):
        self.port, self.enabled = port, enabled
        self._find, self._lan_ip, self._on_status = find_gateway, lan_ip, on_status
        self.status = "disabled" if not enabled else ("no_listener" if not port else "failed")
        self.external_ip: str | None = None
        self._gw: Gateway | None = None
        self._renew: asyncio.Task | None = None
        self._lease = lease

    def _set(self, status: str) -> None:
        self.status = status
        if self._on_status:
            self._on_status(status)

    async def open(self) -> str:
        """Intenta abrir el puerto. Nunca lanza: devuelve el estado final."""
        if not self.enabled:
            self._set("disabled")
        elif not self.port:
            self._set("no_listener")
        else:
            try:
                await self._open()
            except Exception as e:
                log.info("UPnP no disponible: %s", e)
                self._gw = None
                self._set("failed")
        return self.status

    async def _open(self) -> None:
        gw = await asyncio.wait_for(self._find(), SEARCH_TIMEOUT + 6)
        if gw is None:
            self._set("failed")
            return
        ip = self._lan_ip()
        try:
            await gw.add_mapping(self.port, ip, self._lease)
        except Exception as e:  # sin concesiones temporales: reintentar como permanente
            log.debug("el router rechazó una concesión de %s (%s); pruebo permanente", self._lease, e)
            self._lease = timedelta(0)
            await gw.add_mapping(self.port, ip, self._lease)
        self._gw = gw
        try:
            self.external_ip = await gw.external_ip()
        except Exception:
            self.external_ip = None
        self._set("upnp")
        if self._lease:  # renovar antes de que caduque
            self._renew = asyncio.create_task(self._renew_loop(ip))

    async def _renew_loop(self, ip: str) -> None:
        while True:
            await asyncio.sleep(self._lease.total_seconds() / 2)
            try:
                assert self._gw is not None
                await self._gw.add_mapping(self.port, ip, self._lease)
            except Exception as e:
                log.info("no se pudo renovar el mapeo UPnP: %s", e)
                self._set("failed")
                return

    async def close(self) -> None:
        """Quitar el mapeo al salir."""
        if self._renew:
            self._renew.cancel()
            await asyncio.gather(self._renew, return_exceptions=True)
            self._renew = None
        gw, self._gw = self._gw, None
        if gw is not None:
            try:
                await asyncio.wait_for(gw.delete_mapping(self.port), 5)
            except Exception as e:
                log.info("no se pudo cerrar el mapeo UPnP: %s", e)
        if self.enabled and self.port:
            self.status = "failed"
