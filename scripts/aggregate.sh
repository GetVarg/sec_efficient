#!/usr/bin/env bash
# Roda na máquina agregadora (este PC). Puxa os runs/ das auxiliares por SSH,
# em laço, pra uma subpasta por máquina. Idempotente (rsync só traz o novo).
# Uso:  bash scripts/aggregate.sh pedro@192.168.0.11 pedro@192.168.0.12
set -euo pipefail

DEST="${DEST:-$HOME/coord-seg-sla/runs}"
REMOTE_RUNS="${REMOTE_RUNS:-coord-seg-sla/runs}"   # relativo ao home da auxiliar
INTERVAL="${INTERVAL:-120}"   # segundos entre passadas
mkdir -p "$DEST"

if [ "$#" -lt 1 ]; then
  echo "Uso: bash scripts/aggregate.sh <user@host> [<user@host> ...]"
  exit 1
fi

echo "Agregando de: $*  (a cada ${INTERVAL}s; Ctrl-C para parar)"
while true; do
  for host in "$@"; do
    name="${host#*@}"   # usa o IP/host como nome da subpasta
    # --exclude '.pending-*': pastas de runs em andamento (root, 700) — pulamos;
    # só o 'pronto' (world-readable) interessa e é puxado quando o run termina.
    rsync -az --info=stats0 --exclude='.pending-*' "$host:${REMOTE_RUNS}/" "$DEST/$name/" || \
      echo "aviso: falha ao puxar de $host (segue tentando)"
  done
  sleep "$INTERVAL"
done
