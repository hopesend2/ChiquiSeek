#!/usr/bin/env bash
# Construye el Flatpak de ChiquiSeek. Pensado para WSL2/Ubuntu o cualquier Linux.
# Uso: packaging/linux/build.sh [directorio-de-salida]   (por defecto ./dist)
# Desde WSL, el proyecto se copia a ~/ para evitar la lentitud y los permisos de /mnt/<unidad>.
set -euo pipefail

APP_ID=io.github.tgshare
RUNTIME=48
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT="$(realpath -m "${1:-$SRC/dist}")"
WORK="${HOME}/.cache/chiquiseek-build"

for cmd in flatpak flatpak-builder rsync; do
  command -v "$cmd" >/dev/null || { echo "Falta '$cmd'. En Debian/Ubuntu: sudo apt install flatpak flatpak-builder rsync" >&2; exit 1; }
done

flatpak remote-add --user --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo
flatpak install --user -y flathub "org.gnome.Platform//$RUNTIME" "org.gnome.Sdk//$RUNTIME"

mkdir -p "$WORK/src" "$OUT"
rsync -a --delete --exclude .git --exclude build --exclude dist --exclude '.venv' --exclude '__pycache__' \
  "$SRC/" "$WORK/src/"

cd "$WORK/src"
flatpak-builder --user --force-clean --repo="$WORK/repo" "$WORK/build-flatpak" packaging/linux/$APP_ID.yaml
flatpak build-bundle "$WORK/repo" "$OUT/ChiquiSeek.flatpak" "$APP_ID"

echo "Listo: $OUT/ChiquiSeek.flatpak"
echo "Instalar: flatpak install --user $OUT/ChiquiSeek.flatpak && flatpak run $APP_ID"
