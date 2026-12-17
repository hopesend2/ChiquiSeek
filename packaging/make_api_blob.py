"""Genera tgshare/client/_api_blob.py con el api_id/api_hash de Telegram ofuscados (no es cifrado fuerte).

Uso:  python packaging/make_api_blob.py [local.properties]
Lee `telegram.api.id` y `telegram.api.hash` del fichero indicado o, si no, de las variables
TGSHARE_API_ID y TGSHARE_API_HASH.
El resultado está en .gitignore. Sin credenciales no hace nada y el cliente pide las del usuario."""
from __future__ import annotations

import base64
import os
import secrets
import sys
from pathlib import Path

out = Path(__file__).resolve().parents[1] / "tgshare" / "client" / "_api_blob.py"
api_id = api_hash = ""
if len(sys.argv) > 1:
    for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
        k, _, v = line.partition("=")
        if k.strip() == "telegram.api.id":
            api_id = v.strip()
        elif k.strip() == "telegram.api.hash":
            api_hash = v.strip()
else:
    api_id, api_hash = os.environ.get("TGSHARE_API_ID", ""), os.environ.get("TGSHARE_API_HASH", "")
if not (api_id.isdigit() and api_hash):
    out.unlink(missing_ok=True)
    print("Sin credenciales de Telegram incluidas: el asistente las pedirá.")
    raise SystemExit(0)
key = secrets.token_bytes(16)
raw = f"{api_id}:{api_hash}".encode()
blob = base64.b64encode(bytes(b ^ key[i % 16] for i, b in enumerate(raw))).decode()
out.write_text(f'KEY = "{key.hex()}"\nBLOB = "{blob}"\n', encoding="utf-8")
print("Credenciales de Telegram incluidas en el build.")
