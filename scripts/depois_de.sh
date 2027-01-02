#!/usr/bin/env bash
# Fila de espera: roda um comando quando uma sessão tmux (e o processo dela) terminar. Como root, no tmux:
#   sudo tmux new -d -s espera "bash scripts/depois_de.sh val '[s]cripts.rollout_dt' bash scripts/melhor_caso.sh"
# Espera a sessão `val` sumir e nenhum processo casar com o padrão (checa a cada minuto), depois roda o comando.
# Log em fila_espera.log. Para cancelar: sudo tmux kill-session -t espera
set -u
cd "$(dirname "$0")/.." || exit 1
[ $# -ge 3 ] || { echo "uso: depois_de.sh <sessão tmux> <padrão do processo> <comando...>"; exit 1; }
SESSAO=$1; PADRAO=$2; shift 2
echo "$(date) esperando a sessão '$SESSAO' terminar para rodar: $*" >> fila_espera.log
while tmux has-session -t "$SESSAO" 2>/dev/null || pgrep -f "$PADRAO" >/dev/null; do sleep 60; done
sleep 30   # deixa a limpeza do fim (mn -c) terminar
echo "$(date) '$SESSAO' terminou; rodando: $*" >> fila_espera.log
exec "$@"
