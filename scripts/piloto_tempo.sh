#!/usr/bin/env bash
# Piloto de tempo v4 (scripts/piloto_tempo.py; PLANO §12, etapa 2): a mesma linha nas três máquinas.
#   bash scripts/piloto_tempo.sh --checar                         # só confere (sem sudo)
#   sudo tmux new -d -s pt "bash scripts/piloto_tempo.sh"         # dispara (reinicia sozinho se cair)
# Retoma do que já terminou. Saída em runs_pt/<braço>{,_gemeos}/, log em piloto_tempo.log.
set -u
cd "$(dirname "$0")/.." || exit 1
CHECAR=0; [ "${1:-}" = "--checar" ] && CHECAR=1
CFG=/usr/local/etc/snort/snort.lua; IDS=configs/piloto_tempo_ids.json
case "$(hostname)" in
  BOOK-H6JGR19NR1*|book-h6jgr19nr1*) MAQ=book ;;
  DESKTOP-RRPORS0*|desktop-rrpors0*) MAQ=pc4 ;;
  pedro-300E5M-300E5L*)              MAQ=mint35 ;;
  *) echo "máquina desconhecida: $(hostname)"; exit 1 ;;
esac
export PYTHONUNBUFFERED=1
ok=1
check() { if eval "$2"; then echo "OK      $1"; else echo "FALHOU  $1"; ok=0; fi; }
echo "máquina: $MAQ | saída: runs_pt | lista: $IDS"
check "venv do repo"                      '[ -x .venv/bin/python ]'
check "configs c2 e c3"                   'grep -q "fases_em_janelas" configs/step_timing_v4_c2.yaml && grep -q "capture_window_s: 5.0" configs/step_timing_v4_c3.yaml'
check "fases em janelas no código"        'grep -q "def fases_em_janelas" coord_seg_sla/experiments/scenarios.py && grep -q "fases_em_janelas" coord_seg_sla/net/smart_env_base.py'
check "port hopping que remapeia"         'grep -q "def restringir" coord_seg_sla/net/defenses_remtd.py'
check "oráculo no código"                 '[ -f coord_seg_sla/experiments/oraculo.py ] && grep -q "agent.ligar" coord_seg_sla/experiments/collector.py'
check "lista de cenários desta máquina"   '.venv/bin/python -c "import json; assert json.load(open(\"$IDS\"))[\"$MAQ\"]" 2>/dev/null'
check "código importa"                    '.venv/bin/python -c "import scripts.piloto_tempo, coord_seg_sla.net.smart_env_graph" 2>/dev/null'
check "snort.lua"                         '[ -f $CFG ]'
check "nada mais rodando (coleta, validação, melhor caso, outro piloto)" '! pgrep -f "[s]cripts.schedule --queue|[s]cripts.rollout_dt|[s]cripts.melhor_caso rodar|[s]cripts.piloto_tempo rodar" >/dev/null'
[ -f "$IDS" ] && echo "        $(.venv/bin/python -c "import json; print(len(json.load(open('$IDS'))['$MAQ']))" 2>/dev/null) cenários nesta máquina (2 braços × 4 runs)"
[ "$ok" = 1 ] || { echo "PARE: corrija o que FALHOU antes de rodar"; exit 1; }
[ "$CHECAR" = 1 ] && { echo "tudo certo — pode disparar"; exit 0; }
ulimit -n 4096
for i in $(seq 1 50); do
  mn -c >/dev/null 2>&1
  for itf in $(ip -o link show | grep -oE "w[0-9]+_[^ @:]+" | sort -u); do ip link del "$itf" 2>/dev/null; done
  echo "== início $i em $(date) | $MAQ ==" >> piloto_tempo.log
  .venv/bin/python -m scripts.piloto_tempo rodar --maquina "$MAQ" --cfg "$CFG" >> piloto_tempo.log 2>&1
  c=$?
  echo "== saiu com codigo $c em $(date) ==" >> piloto_tempo.log
  [ "$c" -eq 0 ] && break
  sleep 30
done
