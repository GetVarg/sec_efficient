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
# Tudo abaixo pode ser trocado por variável de ambiente (os padrões são os do v1).
# Dataset v2:  REPO_DIR=$HOME/coord-seg-sla-v2 BRANCH=dataset-v2-topologias \
#              SCENARIOS=configs/scenarios_v2.yaml OUTPUT=runs_v2 SESSION=gen2 bash scripts/run_node.sh <shard> <of>
REPO_DIR="${REPO_DIR:-$HOME/coord-seg-sla}"
BRANCH="${BRANCH:-ataques-completos}"
CFG="${CFG:-/usr/local/etc/snort/snort.lua}"
SCENARIOS="${SCENARIOS:-configs/scenarios.yaml}"
OUTPUT="${OUTPUT:-runs}"
SESSION="${SESSION:-gen}"
EXTRA="${EXTRA:-}"          # argumentos extras do schedule (ex.: "--first 120 --max-slots 2 --id-base 20")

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

# 3. disparo com 'sudo tmux': o gerador roda como root e o prompt de senha
# aparece AQUI no terminal. (tmux new -d "sudo ..." morreria: o sudo dentro do
# tmux desacoplado não tem terminal para pedir a senha.) Attach/kill: sudo tmux.
if [ -n "${NO_LAUNCH:-}" ]; then
  echo "preparado (NO_LAUNCH). para disparar:  bash scripts/run_node.sh ${SHARD} ${OF}"
  exit 0
fi
if sudo tmux has-session -t "$SESSION" 2>/dev/null; then
  echo "sessão '${SESSION}' já existe — acompanhe:  sudo tmux attach -t ${SESSION}"
  exit 0
fi
sudo tmux new -d -s "$SESSION" "ulimit -n 4096; cd ${REPO_DIR} && .venv/bin/python -m scripts.schedule \
  --shard ${SHARD} --of ${OF} --cfg ${CFG} --scenarios ${SCENARIOS} --output ${OUTPUT} ${EXTRA}"
echo "nó shard ${SHARD}/${OF} rodando. acompanhe:  sudo tmux attach -t ${SESSION}  (Ctrl+b d para sair)"
