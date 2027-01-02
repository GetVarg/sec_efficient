#!/usr/bin/env bash
# Melhor caso v4 e, em seguida, a coleta v4 (PLANO §14). Disparado pela fila de espera depois da validação:
#   sudo tmux new -d -s espera "bash scripts/depois_de.sh val \"[s]cripts.rollout_dt\" bash scripts/encadear_v4.sh"
# O melhor caso continua sendo o portão: se ele disser NÃO PASSA, pare a coleta (sudo tmux kill-session -t espera).
cd "$(dirname "$0")/.." || exit 1
echo "$(date) encadear_v4: começando o melhor caso v4" >> fila_espera.log
bash scripts/melhor_caso.sh
echo "$(date) encadear_v4: melhor caso terminou (código $?); começando a coleta v4" >> fila_espera.log
bash scripts/coleta_v4.sh
echo "$(date) encadear_v4: coleta v4 terminou (código $?)" >> fila_espera.log
