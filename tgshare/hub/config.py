"""Configuración del hub."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

WS_MAX_DATA = 4 * 1024 * 1024  # `data` de browse_data (protocol.MAX_BROWSE_DATA)
WS_OVERHEAD = 64 * 1024  # el resto del JSON del mensaje


@dataclass
class HubConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    db_path: str = "hub.db"
    trusted_proxy: str = ""  # IP del proxy (Caddy) de la que se acepta X-Forwarded-For
    # relay TCP de respaldo (6.3 paso 4)
    relay_enabled: bool = True
    relay_host: str = "0.0.0.0"  # dónde escucha
    relay_port: int = 8766
    relay_public_host: str = "127.0.0.1"  # lo que se les dice a los clientes (relay_in.host)
    relay_public_port: int = 0  # 0 = el puerto real en el que escucha
    relay_rate_bps: int = 300 * 1024  # por par; 0 = sin límite
    relay_max_pairs: int = 20
    relay_wait: float = 15.0  # espera al segundo extremo
    # tiempos
    ping_interval: float = 30.0
    idle_timeout: float = 90.0
    login_timeout: float = 10.0
    token_ttl: float = 60.0
    # tamaño máximo de un mensaje WebSocket
    max_message: int = WS_MAX_DATA + WS_OVERHEAD
    # argon2: valores bajos solo para tests
    argon2_fast: bool = False


def load_hub_config(path: Path | str | None) -> HubConfig:
    cfg = HubConfig()
    if path and Path(path).exists():
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        for f in fields(HubConfig):
            if f.name in data:
                setattr(cfg, f.name, data[f.name])
    return cfg
