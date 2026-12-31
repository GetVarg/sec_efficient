#!/usr/bin/env bash
# Validação pareada nos cenários de TESTE: dt_best2, dt_iter2, dt_iter2_top3 e o AD original
# (mixture, 3 reps) contra o MESMO 00/A0 de cada cenário, sem exploração (ε=0, 1 rep por modelo).
# Reinicia sozinho se o processo cair (o rollout retoma do que já terminou) e grava tudo em val.log.
#
# Uso (na raiz do repo, numa máquina com Mininet):
#   bash scripts/validacao_loop.sh --checar val_ids/ids_book.json RTG_ITER2 RTG_TOP3   # só confere
#   sudo tmux new -d -s val "bash scripts/validacao_loop.sh val_ids/ids_book.json RTG_ITER2 RTG_TOP3"
set -u

CHECAR=0
if [ "${1:-}" = "--checar" ]; then CHECAR=1; shift; fi
IDS="${1:-}"; RTG_ITER2="${2:-}"; RTG_TOP3="${3:-}"
RTG_BEST2=0.553                      # p95 do dt_best2 — o mesmo usado na validação anterior dele
OUT=runs_val
CFG=/usr/local/etc/snort/snort.lua

numero() { [[ "$1" =~ ^[+-]?[0-9]+([.][0-9]+)?$ ]]; }
ok=1
check() { if eval "$2"; then echo "OK      $1"; else echo "FALHOU  $1"; ok=0; fi; }
check "lista de ids ($IDS)"              '[ -n "$IDS" ] && [ -f "$IDS" ]'
check "RTG do dt_iter2 é número ($RTG_ITER2)" 'numero "$RTG_ITER2"'
check "RTG do dt_iter2_top3 é número ($RTG_TOP3)" 'numero "$RTG_TOP3"'
for m in dt_best2 dt_iter2 dt_iter2_top3; do check "modelo $m/model.pt" "[ -f $m/model.pt ]"; done
check "rollout_dt com --modelo"          'grep -q -- "--modelo" scripts/rollout_dt.py'
check "venv do repo"                      '[ -x .venv/bin/python ]'
if [ -f "$IDS" ]; then echo "        $(python3 -c "import json,sys;print(len(json.load(open(sys.argv[1]))['test_ids']))" "$IDS") cenários nesta máquina"; fi
[ "$ok" = 1 ] || { echo "PARE: corrija o que FALHOU antes de rodar"; exit 1; }
[ "$CHECAR" = 1 ] && { echo "tudo certo — pode disparar"; exit 0; }

ulimit -n 4096
for i in $(seq 1 50); do
  .venv/bin/python -m scripts.rollout_dt --cfg "$CFG" --scenarios configs/scenarios_v2.yaml \
      --test-ids "$IDS" --output "$OUT" --num-workers-global 1 --worker-global-id 0 \
      --epsilon 0 --repetitions 1 \
      --modelo "dt_best2=dt_best2/model.pt@$RTG_BEST2" \
      --modelo "dt_iter2=dt_iter2/model.pt@$RTG_ITER2" \
      --modelo "dt_iter2_top3=dt_iter2_top3/model.pt@$RTG_TOP3" \
      --politica mixture --reps-politica 3 >> val.log 2>&1
  c=$?
  echo "== saiu com codigo $c em $(date) ==" >> val.log
  [ "$c" -eq 0 ] && break
  mn -c >/dev/null 2>&1; sleep 20
done
