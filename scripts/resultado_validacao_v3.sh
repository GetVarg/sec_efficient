#!/usr/bin/env bash
# Junta a validação da v3 das três máquinas e compara, cenário a cenário contra o mesmo A0:
# dt75/dt90/dt95 (o DT com três RTGs) × mixture (a política de coleta). Roda na BOOK, como pedro.
# Pode rodar no meio (mostra o que já terminou). Saída na tela e em resultado_validacao_v3.txt.
#   bash scripts/resultado_validacao_v3.sh
set -u
cd "$(dirname "$0")/.." || exit 1
export PYTHONPATH="$PWD"
exec > >(tee resultado_validacao_v3.txt) 2>&1
for P in mint35:192.168.0.35 pc4:192.168.0.6; do
  M=${P%%:*}; mkdir -p ~/espelho_v3/$M
  rsync -a --prune-empty-dirs --exclude='.pending-*' --include='*/' --include='**/pronto/***' --exclude='*' \
      pedro@${P#*:}:coord-seg-sla-v2/runs_val_v3 ~/espelho_v3/$M/ 2>/dev/null || echo "($M ainda sem runs_val_v3)"
done
R="runs_val_v3 $HOME/espelho_v3/mint35/runs_val_v3 $HOME/espelho_v3/pc4/runs_val_v3"
R=$(for r in $R; do [ -d "$r" ] && echo "$r"; done)
echo "========== VALIDAÇÃO v3 — comparação pareada (base: mixture)"
.venv/bin/python scripts/comparar_pareado.py $R --base mixture
echo "========== só cenários em que o ataque aparece acima de 2× o ruído (0,61)"
.venv/bin/python scripts/comparar_pareado.py $R --base mixture --min-sinal 0.61 | sed -n '1,40p'
echo "========== retorno relativo ao A0 por λ_op"
.venv/bin/python scripts/eval_rollout.py $R --reps 2000
