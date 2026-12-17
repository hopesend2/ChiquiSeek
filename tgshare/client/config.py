"""Carga/guarda config.toml y rutas de datos (platformdirs)."""
from __future__ import annotations

import tomllib
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import platformdirs
import tomli_w

APP_NAME = "tgshare"
# Hub de la red por defecto (como el servidor de Soulseek: lo opera quien mantiene la red, no cada usuario).
# Vacío hasta que haya uno publicado: entonces el asistente pide la dirección. Ejemplo: "wss://hub.tgshare.net".
DEFAULT_HUB_URL = ""


def default_data_dir() -> Path:
    return Path(platformdirs.user_data_dir(APP_NAME, appauthor=False))


@dataclass
class Config:
    # Telegram (cada usuario usa el suyo; nunca incluir uno en el ejecutable)
    api_id: int = 0
    api_hash: str = ""
    # Red tgshare (la contraseña no se guarda aquí)
    hub_url: str = DEFAULT_HUB_URL
    username: str = ""
    peer_port: int = 0            # 0 = elegir uno libre
    upnp: bool = True
    # Transferencias
    download_dir: str = ""        # "" = <data_dir>/downloads (se resuelve en Paths)
    max_uploads: int = 2
    max_downloads: int = 3
    upload_speed_kbps: int = 0    # 0 = sin límite
    download_speed_kbps: int = 0
    tg_daily_limit_gb: int = 20
    cache_max_gb: int = 10
    # Red Soulseek (sin servidor propio; la contraseña no se guarda: se pide al arrancar)
    slsk_enabled: bool = False
    slsk_username: str = ""
    slsk_port: int = 0            # 0 = elegir uno libre al arrancar y guardarlo (se anuncia al servidor)
    slsk_server: str = "server.slsknet.org:2416"  # solo en config.toml, no en la GUI
    ignored_users: list[str] | None = None
    wish_interval_min: int = 30   # cada cuánto se repiten las búsquedas de la lista de deseos (mín. 5)


class Paths:
    """Rutas derivadas del directorio de datos (`--data-dir` permite varias instancias)."""

    def __init__(self, data_dir: Path | str | None = None):
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()

    @property
    def config(self) -> Path:
        return self.data_dir / "config.toml"

    @property
    def db(self) -> Path:
        return self.data_dir / "tgshare.db"

    @property
    def session(self) -> Path:
        return self.data_dir / "telegram.session"

    @property
    def identity(self) -> Path:
        return self.data_dir / "identity.key"

    @property
    def cache(self) -> Path:
        return self.data_dir / "cache"

    @property
    def logs(self) -> Path:
        return self.data_dir / "logs"

    def ensure(self) -> None:
        for d in (self.data_dir, self.cache, self.logs):
            d.mkdir(parents=True, exist_ok=True)

    def download_dir(self, cfg: Config) -> Path:
        return Path(cfg.download_dir) if cfg.download_dir else self.data_dir / "downloads"


def load_config(paths: Paths) -> Config:
    """Lee config.toml; las claves que falten toman el valor por defecto y las desconocidas se ignoran."""
    cfg = Config()
    if paths.config.exists():
        data = tomllib.loads(paths.config.read_text(encoding="utf-8"))
        for f in fields(Config):
            if f.name in data:
                setattr(cfg, f.name, data[f.name])
    if not cfg.api_id or not cfg.api_hash:  # credenciales incluidas en el build, si las hay
        from .builtin_api import builtin_api
        if (b := builtin_api()) is not None:
            cfg.api_id, cfg.api_hash = b
    return cfg


def save_config(paths: Paths, cfg: Config) -> None:
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    data = {k: v for k, v in asdict(cfg).items() if v is not None}  # TOML no tiene null
    tmp = paths.config.with_suffix(".toml.tmp")
    tmp.write_text(tomli_w.dumps(data), encoding="utf-8")
    try:
        tmp.chmod(0o600)  # contiene el api_hash (en Windows no hace nada: ya está en el perfil del usuario)
    except OSError:
        pass
    tmp.replace(paths.config)
