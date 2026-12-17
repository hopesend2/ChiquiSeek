"""Arranque del hub: `tgshare-hub --port 8765 --db hub.db [--config hub.toml]`."""
from __future__ import annotations

import argparse
import asyncio
import logging
from dataclasses import fields
from pathlib import Path

from ..common.logfilter import SecretFilter, quiet_libraries
from .config import HubConfig, load_hub_config
from .server import HubServer


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tgshare-hub", description="Hub central de tgshare.")
    p.add_argument("--config", type=Path, help="fichero TOML con la configuración")
    p.add_argument("--host")
    p.add_argument("--port", type=int)
    p.add_argument("--db", dest="db_path")
    p.add_argument("--trusted-proxy", help="IP del proxy de la que se acepta X-Forwarded-For")
    p.add_argument("--relay-port", type=int)
    p.add_argument("--relay-public-host", help="host con el que los clientes llegan al relay")
    p.add_argument("--no-relay", action="store_true", help="desactivar el relay TCP (relay_enabled=false)")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def config_from_args(args: argparse.Namespace) -> HubConfig:
    cfg = load_hub_config(args.config)
    for f in fields(HubConfig):
        value = getattr(args, f.name, None)
        if value is not None:
            setattr(cfg, f.name, value)
    if args.no_relay:
        cfg.relay_enabled = False
    return cfg


async def run(cfg: HubConfig) -> None:
    hub = await HubServer.create(cfg)
    await hub.start()
    try:
        await asyncio.Event().wait()
    finally:
        await hub.stop()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    for h in logging.getLogger().handlers:  # el hub ve contraseñas y búsquedas: nunca a un log
        h.addFilter(SecretFilter())
    quiet_libraries(level)
    try:
        asyncio.run(run(config_from_args(args)))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
