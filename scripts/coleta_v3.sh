#!/usr/bin/env bash
# Coleta v3 — dataset novo do zero com a config 'trafego' (sonda contínua + tráfego legítimo contínuo).
#
# Os 500 primeiros cenários do banco (configs/scenarios_v2.yaml), na fila `queue_v3` da mint35.
# Por cenário: 00 ×1, A0 ×1, AD (mixture) ×3 em runs_v3/; em ~5% dos cenários, sorteados pelo id,
# gêmeos de controle do 00 e do A0 em runs_v3_gemeos/ (medem o ruído durante a coleta); os 4
# primeiros cenários de cada máquina também ganham gêmeos, para o alarme de ruído sair cedo.
#
# A MESMA linha serve nas três máquinas: o script descobre em qual está pelo hostname.
#   bash scripts/coleta_v3.sh --checar                       # só confere (como pedro, sem sudo)
#   sudo tmux new -d -s coleta "bash scripts/coleta_v3.sh"   # dispara (reinicia sozinho se cair)
#
# Simulações em paralelo: BOOK 2, pc4 2, mint35 1. Para mudar sem editar nada (p.ex. se o
# monitor der ALERTA de ruído):  echo 1 > coleta_v3.slots  e reinicie a sessão tmux `coleta`.
set -u
cd "$(dirname "$0")/.." || exit 1

CHECAR=0
if [ "${1:-}" = "--checar" ]; then CHECAR=1; fi
CENTRAL=192.168.0.35
REPO_CENTRAL=/home/pedro/coord-seg-sla-v2
CFG=/usr/local/etc/snort/snort.lua
TIMING="$(cat coleta_v3.timing 2>/dev/null || echo configs/step_timing_trafego.yaml)"   # echo configs/step_timing_rapido.yaml > coleta_v3.timing
OUT=runs_v3
GEMEOS=0.05

case "$(hostname)" in
  BOOK-H6JGR19NR1*|book-h6jgr19nr1*) MAQ=book;   SLOTS=2; ORDEM=large; FILA="pedro@$CENTRAL:$REPO_CENTRAL" ;;
  DESKTOP-RRPORS0*|desktop-rrpors0*) MAQ=pc4;    SLOTS=2; ORDEM=large; FILA="pedro@$CENTRAL:$REPO_CENTRAL" ;;
  pedro-300E5M-300E5L*)              MAQ=mint35; SLOTS=1; ORDEM=small; FILA="local:$REPO_CENTRAL" ;;
  *) echo "máquina desconhecida: $(hostname) — esperava BOOK, pc4 ou mint35"; exit 1 ;;
esac
export PYTHONUNBUFFERED=1           # linhas do escalonador ([lança]/[fim]) aparecem no log na hora
export SUDO_USER="${SUDO_USER:-pedro}"   # a fila é acessada por ssh como pedro, mesmo rodando como root

fila_status() {
  if [ "$MAQ" = mint35 ]; then
    (cd "$REPO_CENTRAL" && .venv/bin/python -m scripts.queue_v2 status --dir queue_v3)
  elif [ "$(id -u)" = 0 ]; then
    sudo -u "$SUDO_USER" ssh -o BatchMode=yes -o ConnectTimeout=10 "pedro@$CENTRAL" \
      "cd $REPO_CENTRAL && .venv/bin/python -m scripts.queue_v2 status --dir queue_v3"
  else
    ssh -o BatchMode=yes -o ConnectTimeout=10 "pedro@$CENTRAL" \
      "cd $REPO_CENTRAL && .venv/bin/python -m scripts.queue_v2 status --dir queue_v3"
  fi
}

ok=1
check() { if eval "$2"; then echo "OK      $1"; else echo "FALHOU  $1"; ok=0; fi; }
REPS="$(cat coleta_v3.reps 2>/dev/null || echo 3)"   # reps do AD por cenário (echo 2 > coleta_v3.reps)
A0REPS="$(cat coleta_v3.a0reps 2>/dev/null || echo 1)"   # A0 das reps 0..N−1 (echo 3 > coleta_v3.a0reps)
REFAZER="$(cat coleta_v3.refazer 2>/dev/null || echo 1)"   # refazer runs com CPU estourada (echo 0 > coleta_v3.refazer desliga)
echo "config: $TIMING"
echo "máquina: $MAQ | simulações em paralelo: $(cat coleta_v3.slots 2>/dev/null || echo $SLOTS) | reps AD: $REPS | A0 por rep: $A0REPS | refazer se CPU estourar: $REFAZER | fila: $FILA"
check "venv do repo"                          '[ -x .venv/bin/python ]'
check "config trafego ($TIMING)"              'grep -q "traffic_mode: continuous" $TIMING && grep -q "probe_mode: persistent" $TIMING'
check "run_simulation com gêmeos de controle" 'grep -q -- "--gemeos-frac" scripts/run_simulation.py'
check "schedule com --queue-dir"              'grep -q -- "--queue-dir" scripts/schedule.py'
check "sonda contínua instalada"              'grep -q "def stream" coord_seg_sla/net/probe.py'
check "tráfego contínuo instalado"            'grep -q "_start_continuous_traffic" coord_seg_sla/net/smart_network/fabric_base.py'
check "modo da mixture gravado por passo"     'grep -q "policy_mode" coord_seg_sla/experiments/collector.py && grep -q "last_mode" coord_seg_sla/experiments/policies.py'
check "A0 por repetição instalado"            'grep -q -- "--a0-reps" scripts/run_simulation.py && grep -q -- "--a0-reps" scripts/schedule.py'
check "refazer por CPU instalado"             'grep -q -- "--refazer-cpu-max" scripts/run_simulation.py && grep -q -- "--refazer-cpu-max" scripts/schedule.py'
check "processamento rápido (se a config pedir)"  '! grep -q "processing: rapido" $TIMING || [ -f coord_seg_sla/net/smart_network/pcap_rapido.py ]'
check "código importa"                        '.venv/bin/python -c "import scripts.run_simulation, scripts.schedule, scripts.monitor_coleta" 2>/dev/null'
check "snort.lua"                             '[ -f $CFG ]'
check "piloto parado"                         '! pgrep -f "[p]iloto_gemeos" >/dev/null'
check "nenhuma outra coleta rodando"          '! pgrep -f "[s]cripts.schedule --queue" >/dev/null'
FS="$(fila_status 2>&1)"
check "fila queue_v3 acessível" 'echo "$FS" | python3 -c "import json,sys; t=json.load(sys.stdin)[\"total\"]; print(\"        fila com\", sum(t.values()), \"cenários\"); sys.exit(sum(t.values())==0)"'
[ "$ok" = 1 ] || { echo "PARE: corrija o que FALHOU antes de rodar"; echo "$FS" | tail -n 3; exit 1; }
[ "$CHECAR" = 1 ] && { echo "tudo certo — pode disparar"; exit 0; }

ulimit -n 4096
for i in $(seq 1 50); do
  mn -c >/dev/null 2>&1
  for itf in $(ip -o link show | grep -oE "w[0-9]+_[^ @:]+" | sort -u); do ip link del "$itf" 2>/dev/null; done
  S="$(cat coleta_v3.slots 2>/dev/null || echo $SLOTS)"
  echo "== início $i em $(date) | $MAQ | $S simulação(ões) ==" >> coleta_v3.log
  .venv/bin/python -m scripts.schedule --queue "$FILA" --queue-dir queue_v3 --worker-name "$MAQ" \
      --max-slots "$S" --claim-order "$ORDEM" --scenarios configs/scenarios_v2.yaml --timing "$TIMING" \
      --cfg "$CFG" --output "$OUT" --repetitions "$REPS" --gemeos-frac "$GEMEOS" --gemeos-iniciais 4 --a0-reps "$A0REPS" --refazer-cpu-max "$REFAZER" --refazer-cpu-limite 0.2 >> coleta_v3.log 2>&1
  c=$?
  echo "== saiu com codigo $c em $(date) ==" >> coleta_v3.log
  [ "$c" -eq 0 ] && break
  sleep 30
done
