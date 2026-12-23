"""Carga/guarda config.toml y rutas de datos (platformdirs)."""
from __future__ import annotations

import logging
import tomllib
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import platformdirs
import tomli_w

APP_NAME = "tgshare"
log = logging.getLogger(__name__)


def default_data_dir() -> Path:
    return Path(platformdirs.user_data_dir(APP_NAME, appauthor=False))


@dataclass
class Config:
    # Telegram (cada usuario usa el suyo; nunca incluir uno en el ejecutable)
    api_id: int = 0
    api_hash: str = ""
    upnp: bool = True
    # Transferencias
    download_dir: str = ""        # "" = <data_dir>/downloads (se resuelve en Paths)
    max_uploads: int = 2
    upload_speed_kbps: int = 0    # 0 = sin límite
    download_speed_kbps: int = 0
    tg_daily_limit_gb: int = 20
    cache_max_gb: int = 10
    # Red Soulseek (sin servidor propio; la contraseña nunca va aquí: ver credentials.py)
    slsk_enabled: bool = False
    slsk_username: str = ""
    slsk_remember: bool = True    # recordar la contraseña (cifrada por Windows) y entrar solo al arrancar
    slsk_port: int = 0            # 0 = elegir uno libre al arrancar y guardarlo (se anuncia al servidor)
    slsk_server: str = "server.slsknet.org:2416"  # solo en config.toml, no en la GUI
    ignored_users: list[str] | None = None
    wish_interval_min: int = 30   # cada cuánto se repiten las búsquedas de la lista de deseos (mín. 5)
    language: str = "auto"        # "auto" (el del sistema) | "es" | "en"
    # api_id/api_hash vienen del blob del build: no se persisten (lo marca solo el código)
    api_builtin: bool = field(default=False, repr=False)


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
    def credentials(self) -> Path:
        return self.data_dir / "soulseek.cred"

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


# Rangos admitidos (mín., máx.); fuera de rango se recorta al límite.
_RANGES: dict[str, tuple[int, int]] = {
    "slsk_port": (1024, 65534),   # además se admite 0 (= elegir uno libre)
    "max_uploads": (1, 50),
    "upload_speed_kbps": (0, 10**9),
    "download_speed_kbps": (0, 10**9),
    "tg_daily_limit_gb": (0, 10000),
    "cache_max_gb": (1, 10000),
    "wish_interval_min": (5, 1440),
}


def _coerce(name: str, value, default):
    """Devuelve el valor válido para `name` o `default` si el tipo no encaja (con aviso)."""
    ok = True
    if name == "language":
        if value in ("auto", "es", "en"):
            return value
        log.warning("config.toml: idioma no válido: %r (se usa 'auto')", value)
        return default
    if name == "ignored_users":
        ok = value is None or (isinstance(value, list) and all(isinstance(x, str) for x in value))
    elif isinstance(default, bool):
        ok = isinstance(value, bool)
    elif isinstance(default, int):
        if isinstance(value, str) and value.isascii() and value.isdigit():
            value = int(value)
        ok = isinstance(value, int) and not isinstance(value, bool)
    elif isinstance(default, str):
        ok = isinstance(value, str)
    if not ok:
        log.warning("config.toml: valor no válido para %s: %r (se usa %r)", name, value, default)
        return default
    if name in _RANGES:
        lo, hi = _RANGES[name]
        fixed = value
        if name == "slsk_port" and value == 0:
            return 0
        fixed = min(max(value, lo), hi)
        if name == "slsk_port" and value < 0:
            fixed = 0
        if fixed != value:
            log.warning("config.toml: %s=%r fuera de rango, se usa %r", name, value, fixed)
        return fixed
    return value


def load_config(paths: Paths) -> Config:
    """Lee config.toml, validando tipos y rangos; lo que falte o no sea válido toma el valor por defecto."""
    cfg = Config()
    if paths.config.exists():
        data = tomllib.loads(paths.config.read_text(encoding="utf-8"))
        known = {f.name for f in fields(Config)}
        for key in data:
            if key not in known or key == "api_builtin":
                log.info("config.toml: clave desconocida ignorada: %s", key)
        for f in fields(Config):
            if f.name != "api_builtin" and f.name in data:
                setattr(cfg, f.name, _coerce(f.name, data[f.name], getattr(Config(), f.name)))
    if not cfg.api_id or not cfg.api_hash:  # credenciales incluidas en el build, si las hay
        from .builtin_api import builtin_api
        if (b := builtin_api()) is not None:
            cfg.api_id, cfg.api_hash = b
            cfg.api_builtin = True
    return cfg


def save_config(paths: Paths, cfg: Config) -> None:
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    skip = {"api_builtin"} | ({"api_id", "api_hash"} if cfg.api_builtin else set())
    data = {k: v for k, v in asdict(cfg).items() if v is not None and k not in skip}  # TOML no tiene null
    tmp = paths.config.with_suffix(".toml.tmp")
    tmp.write_text(tomli_w.dumps(data), encoding="utf-8")
    try:
        tmp.chmod(0o600)  # contiene el api_hash (en Windows no hace nada: ya está en el perfil del usuario)
    except OSError:
        pass
    tmp.replace(paths.config)
