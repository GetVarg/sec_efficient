#!/usr/bin/env bash
# Traz UM nó da coleta distribuída pra vida: clona/atualiza o repo, instala as
# dependências (só se faltarem) e dispara a geração da sua fatia em tmux.
# Idempotente — pode rodar de novo a qualquer momento (retoma de onde parou).
#
# Uso:   bash run_node.sh <shard> [of]        (of padrão 3)
#   shard = índice desta máquina (0, 1, 2, ...);  of = total de máquinas.
#
# Numa máquina nova, sem o repo ainda, um comando só:
#   curl -fsSL https://raw.githubusercontent.com/GetVarg/sec_efficient/ataques-completos/scripts/run_node.sh | bash -s -- <shard>
#
# Só preparar (clonar + instalar), sem disparar:  NO_LAUNCH=1 bash run_node.sh <shard>
set -euo pipefail

SHARD="${1:?Uso: run_node.sh <shard> [of]   (ex.: run_node.sh 1)}"
OF="${2:-3}"
REPO_URL="https://github.com/GetVarg/sec_efficient"
REPO_DIR="$HOME/coord-seg-sla"
BRANCH="ataques-completos"
CFG="${CFG:-/usr/local/etc/snort/snort.lua}"

echo "== nó shard ${SHARD}/${OF} =="

# 1. repo presente e na branch certa
if [ ! -d "$REPO_DIR/.git" ]; then
  git clone "$REPO_URL" "$REPO_DIR"
fi
cd "$REPO_DIR"
git fetch origin && git checkout "$BRANCH" && git pull --ff-only
git submodule update --init --recursive   # external/SMART, external/REMTD

# 2. dependências — bootstrap é lento (build do Snort), então só roda se faltar algo
if [ ! -d .venv ] || ! command -v snort >/dev/null 2>&1; then
  echo "== dependências ausentes: rodando bootstrap =="
  bash scripts/bootstrap.sh
else
  echo "== dependências já presentes: pulando bootstrap =="
fi
command -v tmux >/dev/null 2>&1 || sudo apt-get install -y tmux

# 3. disparo
if [ -n "${NO_LAUNCH:-}" ]; then
  echo "preparado (NO_LAUNCH). para disparar:  bash scripts/run_node.sh ${SHARD} ${OF}"
  exit 0
fi
if tmux has-session -t gen 2>/dev/null; then
  echo "sessão tmux 'gen' já existe — acompanhe com:  tmux attach -t gen"
  exit 0
fi
tmux new -d -s gen "sudo .venv/bin/python -m scripts.schedule \
  --shard ${SHARD} --of ${OF} --cfg ${CFG} --output runs"
echo "nó shard ${SHARD}/${OF} rodando em tmux 'gen'. acompanhe:  tmux attach -t gen"
