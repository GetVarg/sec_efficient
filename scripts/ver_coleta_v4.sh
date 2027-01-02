#!/usr/bin/env bash
# Monitor da coleta v4 (na BOOK, como pedro): mede cada máquina, junta e aplica a regra de paralelismo (§14).
#   bash scripts/ver_coleta_v4.sh            # tabela + REGRA DA v4 por máquina
#   bash scripts/ver_coleta_v4.sh --detalhe  # também cada par de gêmeos
set -u
cd "$(dirname "$0")/.." || exit 1
T=$(mktemp -d)
M='cd ~/coord-seg-sla-v2 && PYTHONPATH=$PWD .venv/bin/python -m scripts.monitor_coleta medir --raiz runs_v4 --repeticoes 5'
bash -c "$M" > "$T/book.json" 2>/dev/null
ssh pedro@192.168.0.6 "$M" > "$T/pc4.json" 2>/dev/null
ssh pedro@192.168.0.35 "$M" > "$T/mint35.json" 2>/dev/null
ssh pedro@192.168.0.35 "cd ~/coord-seg-sla-v2 && .venv/bin/python -m scripts.queue_v2 status --dir queue_v4" > "$T/fila.json" 2>/dev/null
PYTHONPATH="$PWD" .venv/bin/python -m scripts.monitor_coleta juntar "$T"/book.json "$T"/pc4.json "$T"/mint35.json \
    --fila "$T/fila.json" --total 200 --regra-v4 "$@"
rm -rf "$T"
