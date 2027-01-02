#!/usr/bin/env bash
# Coleta v4 (docs/PLANO_ESTABILIZACAO_AMOSTRAS.md §14) — só se o melhor caso v4 passar.
#
# Cenários de TREINO de configs/split_v4.json (os mesmos 350 de treino da v3; validação e teste também são os
# mesmos 50/100), na fila `queue_v4` da mint35. Config configs/step_timing_v4.yaml: ataque de
# 3–4 janelas, medição de 2,5 s com 5 s de folga (tempo da v3), port hopping que remapeia, filtrar/limitar origem. Por cenário: 00 ×1,
# A0 ×1, AD (mixture) ×5 em runs_v4/; gêmeos de controle em ~5% dos cenários (e nos 4 primeiros de cada
# máquina) em runs_v4_gemeos/.
#
# A MESMA linha serve nas três máquinas:
#   bash scripts/coleta_v4.sh --checar                        # só confere (como pedro, sem sudo)
#   sudo tmux new -d -s coleta4 "bash scripts/coleta_v4.sh"   # dispara (reinicia sozinho se cair)
#
# Porte (§17): a pc4 e a mint35 só pegam cenários pequenos (strata.size = small); a BOOK pega qualquer um,
# os maiores primeiro. Simulações em paralelo: BOOK 3, pc4 2, mint35 1 (o processamento ficou 17–106× mais rápido desde que 2
# estouravam a CPU). REGRA fixada antes (§14), aplicada SOZINHA pelo vigia (scripts/vigia_v4.py, log em
# vigia_v4.log): nas primeiras ~3 h, se o ruído dos gêmeos ou o ritmo desta máquina estourar, ela cai para 1.
set -u
cd "$(dirname "$0")/.." || exit 1

CHECAR=0
if [ "${1:-}" = "--checar" ]; then CHECAR=1; fi
CENTRAL=192.168.0.35
REPO_CENTRAL=/home/pedro/coord-seg-sla-v2
CFG=/usr/local/etc/snort/snort.lua
TIMING="$(cat coleta_v4.timing 2>/dev/null || echo configs/step_timing_v4.yaml)"
OUT=runs_v4
GEMEOS=0.05
# fração de gêmeos sobrescrevível por máquina (PLANO §18.1: mais gêmeos dos cenários grandes à noite na BOOK)
[ -f coleta_v4.gemeos ] && GEMEOS="$(cat coleta_v4.gemeos)"

case "$(hostname)" in
  BOOK-H6JGR19NR1*|book-h6jgr19nr1*) MAQ=book;   SLOTS=3; ORDEM=large; TAM="";              FILA="pedro@$CENTRAL:$REPO_CENTRAL" ;;
  DESKTOP-RRPORS0*|desktop-rrpors0*) MAQ=pc4;    SLOTS=2; ORDEM=large; TAM="--tamanho small"; FILA="pedro@$CENTRAL:$REPO_CENTRAL" ;;
  pedro-300E5M-300E5L*)              MAQ=mint35; SLOTS=1; ORDEM=small; TAM="--tamanho small"; FILA="local:$REPO_CENTRAL" ;;
  *) echo "máquina desconhecida: $(hostname) — esperava BOOK, pc4 ou mint35"; exit 1 ;;
esac
export PYTHONUNBUFFERED=1           # linhas do escalonador ([lança]/[fim]) aparecem no log na hora
export SUDO_USER="${SUDO_USER:-pedro}"   # a fila é acessada por ssh como pedro, mesmo rodando como root

fila_status() {
  if [ "$MAQ" = mint35 ]; then
    (cd "$REPO_CENTRAL" && .venv/bin/python -m scripts.queue_v2 status --dir queue_v4)
  elif [ "$(id -u)" = 0 ]; then
    sudo -u "$SUDO_USER" ssh -o BatchMode=yes -o ConnectTimeout=10 "pedro@$CENTRAL" \
      "cd $REPO_CENTRAL && .venv/bin/python -m scripts.queue_v2 status --dir queue_v4"
  else
    ssh -o BatchMode=yes -o ConnectTimeout=10 "pedro@$CENTRAL" \
      "cd $REPO_CENTRAL && .venv/bin/python -m scripts.queue_v2 status --dir queue_v4"
  fi
}

ok=1
check() { if eval "$2"; then echo "OK      $1"; else echo "FALHOU  $1"; ok=0; fi; }
REPS="$(cat coleta_v4.reps 2>/dev/null || echo 5)"   # reps do AD por cenário
REFAZER="$(cat coleta_v4.refazer 2>/dev/null || echo 1)"   # refazer runs com CPU estourada (echo 0 > coleta_v4.refazer desliga)
echo "config: $TIMING"
echo "máquina: $MAQ ${TAM:+($TAM)} | simulações em paralelo: $(cat coleta_v4.slots 2>/dev/null || echo $SLOTS) | reps AD: $REPS | refazer se CPU estourar: $REFAZER | fila: $FILA"
check "venv do repo"                          '[ -x .venv/bin/python ]'
check "config trafego ($TIMING)"              'grep -q "traffic_mode: continuous" $TIMING && grep -q "probe_mode: persistent" $TIMING'
check "run_simulation com gêmeos de controle" 'grep -q -- "--gemeos-frac" scripts/run_simulation.py'
check "schedule com --queue-dir"              'grep -q -- "--queue-dir" scripts/schedule.py'
check "sonda contínua instalada"              'grep -q "def stream" coord_seg_sla/net/probe.py'
check "tráfego contínuo instalado"            'grep -q "_start_continuous_traffic" coord_seg_sla/net/smart_network/fabric_base.py'
check "modo da mixture gravado por passo"     'grep -q "policy_mode" coord_seg_sla/experiments/collector.py && grep -q "last_mode" coord_seg_sla/experiments/policies.py'
check "refazer por CPU instalado"             'grep -q -- "--refazer-cpu-max" scripts/run_simulation.py && grep -q -- "--refazer-cpu-max" scripts/schedule.py'
check "processamento rápido (se a config pedir)"  '! grep -q "processing: rapido" $TIMING || [ -f coord_seg_sla/net/smart_network/pcap_rapido.py ]'
check "código importa"                        '.venv/bin/python -c "import scripts.run_simulation, scripts.schedule, scripts.monitor_coleta, scripts.vigia_v4" 2>/dev/null'
check "escalonador relê o nº de simulações"    'grep -q -- "--slots-arquivo" scripts/schedule.py'
check "snort.lua"                             '[ -f $CFG ]'
check "config v4 (fases, defesas, tempo da v3)"  'grep -q "fases_em_janelas" $TIMING && grep -q "filtro_origem: true" $TIMING && grep -q "processing_budget_s: 5.0" $TIMING && grep -q "action_timing: window" $TIMING'
check "filtro por grupo e fila por tamanho"     'grep -q "origens_filtradas" coord_seg_sla/net/smart_env_graph.py && grep -q -- "--tamanho" scripts/schedule.py'
check "defesas da v4 no código"                  'grep -q "_reiniciar_com_pausa" coord_seg_sla/net/defenses_remtd.py && grep -q "def filtrar_origem" coord_seg_sla/net/smart_network/fabric_graph.py && grep -q "def fases_em_janelas" coord_seg_sla/experiments/scenarios.py'
check "validação e melhor caso parados"          '! pgrep -f "[s]cripts.rollout_dt|[s]cripts.melhor_caso rodar" >/dev/null'
check "nenhuma outra coleta rodando"          '! pgrep -f "[s]cripts.schedule --queue" >/dev/null'
FS="$(fila_status 2>&1)"
check "fila queue_v4 acessível" 'echo "$FS" | python3 -c "import json,sys; t=json.load(sys.stdin)[\"total\"]; print(\"        fila com\", sum(t.values()), \"cenários\"); sys.exit(sum(t.values())==0)"'
[ "$ok" = 1 ] || { echo "PARE: corrija o que FALHOU antes de rodar"; echo "$FS" | tail -n 3; exit 1; }
[ "$CHECAR" = 1 ] && { echo "tudo certo — pode disparar"; exit 0; }

# vigia da regra de paralelismo (§14): confere a cada 20 min nas primeiras 3 h e, se falhar, baixa para 1
# (escreve coleta_v4.slots; o escalonador relê e para de lançar até sobrar 1)
pgrep -f "[s]cripts.vigia_v4" >/dev/null || nohup .venv/bin/python -m scripts.vigia_v4 >> vigia_v4.log 2>&1 &
ulimit -n 4096
for i in $(seq 1 50); do
  mn -c >/dev/null 2>&1
  for itf in $(ip -o link show | grep -oE "w[0-9]+_[^ @:]+" | sort -u); do ip link del "$itf" 2>/dev/null; done
  S="$(cat coleta_v4.slots 2>/dev/null || echo $SLOTS)"
  echo "== início $i em $(date) | $MAQ | $S simulação(ões) ==" >> coleta_v4.log
  .venv/bin/python -m scripts.schedule --queue "$FILA" --queue-dir queue_v4 --worker-name "$MAQ" \
      --max-slots "$S" $TAM --slots-arquivo coleta_v4.slots --claim-order "$ORDEM" --scenarios configs/scenarios_v2.yaml --timing "$TIMING" \
      --cfg "$CFG" --output "$OUT" --repetitions "$REPS" --gemeos-frac "$GEMEOS" --gemeos-iniciais 4 --refazer-cpu-max "$REFAZER" --refazer-cpu-limite 0.2 >> coleta_v4.log 2>&1
  c=$?
  echo "== saiu com codigo $c em $(date) ==" >> coleta_v4.log
  [ "$c" -eq 0 ] && break
  sleep 30
done
