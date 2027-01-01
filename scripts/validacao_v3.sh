#!/usr/bin/env bash
# Validação da v3: o DT treinado como decision engine nos 50 cenários de VALIDAÇÃO (nunca no teste).
#
# Por cenário, contra o MESMO 00/A0 (comparação pareada): cada DT de validacao_v3.modelos (um por λ_op)
# com RTG = p90 e p95 dos seus retornos de treino, e a mixture (a política de coleta) ×3. Os
# runs da mixture também servem de dado offline da validação, no mesmo formato da coleta.
# Os cenários de cada máquina estão em configs/val_v3_maquinas.json (a mint35 fica com os menores).
#
# A MESMA linha serve nas três máquinas: o script descobre em qual está pelo hostname.
#   bash scripts/validacao_v3.sh --checar                          # só confere (sem sudo)
#   sudo tmux new -d -s val "bash scripts/validacao_v3.sh"         # dispara (reinicia sozinho se cair)
# Retoma do que já terminou: um run com pronto/ não é refeito. Log em validacao_v3.log.
set -u
cd "$(dirname "$0")/.." || exit 1

CHECAR=0
if [ "${1:-}" = "--checar" ]; then CHECAR=1; fi
CFG=/usr/local/etc/snort/snort.lua
TIMING=configs/step_timing_v3.yaml
IDS=configs/val_v3_maquinas.json
OUT=runs_val_v3
# Modelos a validar: um por λ_op, listados em validacao_v3.modelos pelo treino_v3.sh (ex.: "l015 l005 l0");
# cada um roda com RTG = p90 e p95 dos seus retornos de treino (dt_v3_<tag>/rtg.json).
MODELOS="$(cat validacao_v3.modelos 2>/dev/null)"

case "$(hostname)" in
  BOOK-H6JGR19NR1*|book-h6jgr19nr1*) MAQ=book ;;
  DESKTOP-RRPORS0*|desktop-rrpors0*) MAQ=pc4 ;;
  pedro-300E5M-300E5L*)              MAQ=mint35 ;;
  *) echo "máquina desconhecida: $(hostname) — esperava BOOK, pc4 ou mint35"; exit 1 ;;
esac
export PYTHONUNBUFFERED=1

rtg() { .venv/bin/python -c "import json,sys; print(json.load(open(sys.argv[1]+'/rtg.json'))[sys.argv[2]])" "$1" "$2" 2>/dev/null; }
numero() { [[ "$1" =~ ^[+-]?[0-9]+([.][0-9]+)?([eE][+-]?[0-9]+)?$ ]]; }
ARGS=(); RUIM=""
for T in $MODELOS; do
  for P in p90 p95; do
    R="$(rtg dt_v3_$T $P)"
    if [ -f dt_v3_$T/model.pt ] && numero "$R"; then ARGS+=(--modelo "${T}${P}=dt_v3_$T/model.pt@$R"); else RUIM="$RUIM dt_v3_$T($P)"; fi
  done
done

ok=1
check() { if eval "$2"; then echo "OK      $1"; else echo "FALHOU  $1"; ok=0; fi; }
echo "máquina: $MAQ | config: $TIMING | saída: $OUT"
check "venv do repo"                      '[ -x .venv/bin/python ]'
check "config v3 ($TIMING)"               'grep -q "action_timing: immediate" $TIMING && grep -q "capture_mode: continuous" $TIMING'
check "modelos em validacao_v3.modelos ($MODELOS)" '[ -n "$MODELOS" ]'
check "model.pt e RTGs de cada modelo${RUIM:+ — faltam:$RUIM}" '[ -z "$RUIM" ] && [ ${#ARGS[@]} -gt 0 ]'
for ((k=1; k<${#ARGS[@]}; k+=2)); do echo "        ${ARGS[$k]}"; done
check "lista de cenários desta máquina"   '.venv/bin/python -c "import json; assert json.load(open(\"$IDS\"))[\"$MAQ\"]" 2>/dev/null'
check "nenhum cenário de teste na lista"  '.venv/bin/python -c "import json; v=set(json.load(open(\"$IDS\"))[\"$MAQ\"]); t=set(json.load(open(\"configs/split_v3.json\"))[\"test\"]); assert not v & t" 2>/dev/null'
check "rollout_dt com --ids/--chave"      'grep -q -- "--chave" scripts/rollout_dt.py'
check "código importa"                    '.venv/bin/python -c "import scripts.rollout_dt" 2>/dev/null'
check "snort.lua"                         '[ -f $CFG ]'
check "coleta parada"                     '! pgrep -f "[s]cripts.schedule --queue" >/dev/null'
check "nenhuma outra validação rodando"   '! pgrep -f "[s]cripts.rollout_dt" >/dev/null'
[ -f "$IDS" ] && echo "        $(.venv/bin/python -c "import json; print(len(json.load(open('$IDS'))['$MAQ']))" 2>/dev/null) cenários nesta máquina"
[ "$ok" = 1 ] || { echo "PARE: corrija o que FALHOU antes de rodar"; exit 1; }
[ "$CHECAR" = 1 ] && { echo "tudo certo — pode disparar"; exit 0; }

ulimit -n 4096
for i in $(seq 1 50); do
  mn -c >/dev/null 2>&1
  for itf in $(ip -o link show | grep -oE "w[0-9]+_[^ @:]+" | sort -u); do ip link del "$itf" 2>/dev/null; done
  echo "== início $i em $(date) | $MAQ ==" >> validacao_v3.log
  .venv/bin/python -m scripts.rollout_dt --cfg "$CFG" --scenarios configs/scenarios_v2.yaml --timing "$TIMING" \
      --ids "$IDS" --chave "$MAQ" --output "$OUT" --num-workers-global 1 --worker-global-id 0 \
      --epsilon 0 --repetitions 1 \
      "${ARGS[@]}" \
      --politica mixture --reps-politica 3 >> validacao_v3.log 2>&1
  c=$?
  echo "== saiu com codigo $c em $(date) ==" >> validacao_v3.log
  [ "$c" -eq 0 ] && break
  sleep 30
done
