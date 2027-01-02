#!/usr/bin/env bash
# Experimento do melhor caso (scripts/melhor_caso.py): a mesma linha nas três máquinas.
#   bash scripts/melhor_caso.sh --checar                          # só confere (sem sudo)
#   sudo tmux new -d -s mc "bash scripts/melhor_caso.sh"          # dispara (reinicia sozinho se cair)
# Retoma do que já terminou. Saída em runs_mc/, log em melhor_caso.log.
set -u
cd "$(dirname "$0")/.." || exit 1
CHECAR=0; ETAPA1=0; V4=0
for a in "$@"; do case "$a" in --checar) CHECAR=1 ;; --etapa1) ETAPA1=1 ;; --v4) V4=1 ;; esac; done
# --etapa1 (PLANO §12): 30 cenários com ≥ 2 janelas de ataque, só atual_ph/forte_ph/atual_rd, ordem sorteada
# --v4 (PLANO §13): catálogo completo da v4 no tempo novo — 00/A0 e oráculos v4_ph, v4_fo, v4_lo com
#   configs/step_timing_v4.yaml (ataque de 3–4 janelas), ordem sorteada; serve também de teste de funcionamento
if [ "$V4" = 1 ]; then
  IDS=configs/melhor_caso_v4_ids.json; OUT=runs_mc_v4; LOG=melhor_caso_v4.log
  EXTRA=(--ids "$IDS" --runs v4_ph,v4_fo,v4_lo --sortear-ordem --base v4 --output "$OUT")
elif [ "$ETAPA1" = 1 ]; then
  IDS=configs/melhor_caso2_ids.json; OUT=runs_mc2; LOG=melhor_caso2.log
  EXTRA=(--ids "$IDS" --runs atual_ph,forte_ph,atual_rd --sortear-ordem --output "$OUT")
else
  IDS=configs/melhor_caso_ids.json; OUT=runs_mc; LOG=melhor_caso.log; EXTRA=()
fi
CFG=/usr/local/etc/snort/snort.lua
case "$(hostname)" in
  BOOK-H6JGR19NR1*|book-h6jgr19nr1*) MAQ=book ;;
  DESKTOP-RRPORS0*|desktop-rrpors0*) MAQ=pc4 ;;
  pedro-300E5M-300E5L*)              MAQ=mint35 ;;
  *) echo "máquina desconhecida: $(hostname)"; exit 1 ;;
esac
export PYTHONUNBUFFERED=1
ok=1
check() { if eval "$2"; then echo "OK      $1"; else echo "FALHOU  $1"; ok=0; fi; }
echo "máquina: $MAQ | saída: $OUT | lista: $IDS"
check "venv do repo"                     '[ -x .venv/bin/python ]'
check "config atual e forte"             '[ -f configs/step_timing_v3.yaml ] && grep -q "port_hopping: remapear" configs/step_timing_v3_defesas.yaml'
[ "$V4" = 1 ] && check "config v4 (fases em janelas, filtro por origem)" 'grep -q "fases_em_janelas" configs/step_timing_v4.yaml && grep -q "filtro_origem: true" configs/step_timing_v4.yaml && grep -q "def filtrar_origem" coord_seg_sla/net/smart_network/fabric_graph.py'
[ "$ETAPA1" = 1 ] && check "forte = só o port hopping (sem banda/réplicas)" '! grep -qE "^ *(bw_passo|replicas_todo_ip)" configs/step_timing_v3_defesas.yaml'
check "defesas reforçadas no código"     'grep -q "def restringir" coord_seg_sla/net/defenses_remtd.py && grep -q "replicas_todo_ip" coord_seg_sla/net/smart_network/fabric_graph.py'
check "oráculo no código"                '[ -f coord_seg_sla/experiments/oraculo.py ] && grep -q "agent.ligar" coord_seg_sla/experiments/collector.py'
check "lista de cenários desta máquina"  '.venv/bin/python -c "import json; assert json.load(open(\"$IDS\"))[\"$MAQ\"]" 2>/dev/null'
check "código importa"                   '.venv/bin/python -c "import scripts.melhor_caso, coord_seg_sla.experiments.oraculo" 2>/dev/null'
check "snort.lua"                        '[ -f $CFG ]'
check "coleta parada"                    '! pgrep -f "[s]cripts.schedule --queue" >/dev/null'
check "validação parada"                 '! pgrep -f "[s]cripts.rollout_dt" >/dev/null'
check "nenhum outro melhor caso rodando" '! pgrep -f "[s]cripts.melhor_caso rodar" >/dev/null'
[ -f "$IDS" ] && echo "        $(.venv/bin/python -c "import json; print(len(json.load(open('$IDS'))['$MAQ']))" 2>/dev/null) cenários nesta máquina"
[ "$ok" = 1 ] || { echo "PARE: corrija o que FALHOU antes de rodar"; exit 1; }
[ "$CHECAR" = 1 ] && { echo "tudo certo — pode disparar"; exit 0; }
ulimit -n 4096
for i in $(seq 1 50); do
  mn -c >/dev/null 2>&1
  for itf in $(ip -o link show | grep -oE "w[0-9]+_[^ @:]+" | sort -u); do ip link del "$itf" 2>/dev/null; done
  echo "== início $i em $(date) | $MAQ ==" >> "$LOG"
  .venv/bin/python -m scripts.melhor_caso rodar --maquina "$MAQ" --cfg "$CFG" "${EXTRA[@]}" >> "$LOG" 2>&1
  c=$?
  echo "== saiu com codigo $c em $(date) ==" >> "$LOG"
  [ "$c" -eq 0 ] && break
  sleep 30
done
