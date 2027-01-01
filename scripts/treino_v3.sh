#!/usr/bin/env bash
# Da coleta v3 ao modelo pronto para a validação, em ordem (roda na BOOK, como pedro, coleta parada):
#
#   1. copia as pastas pronto/ da mint35 e da pc4 (só o que a análise usa);
#   2. REVISÃO dos dados (scripts/validar_coleta.py, critérios fixados antes): se REPROVAR, para aqui;
#   3. teste de aprendibilidade só nos cenários de treino (informativo, não bloqueia);
#   4. referência: resultados anteriores guardados na BOOK (dados antigos, outra medição);
#   5. separa SÓ os cenários de treino e manda para o galactus; treina o DT lá
#      (parada antecipada com 10% do próprio treino: a validação do split fica para o rollout);
#   6. traz o modelo (dt_v3/) e copia para a mint35 e a pc4, junto com o código da validação.
#
# Tudo vai para a tela e para treino_v3.txt.   Uso:  bash scripts/treino_v3.sh
# Só as etapas 1–4 (sem treinar):                     bash scripts/treino_v3.sh --so-revisar
# Um modelo por λ_op, sem refazer a revisão:          bash scripts/treino_v3.sh --so-treino --lambdas "0.15 0.05 0"
set -u
cd "$(dirname "$0")/.." || exit 1
SO_REVISAR=0; SO_TREINO=0; LAMBDAS="0.15"
while [ $# -gt 0 ]; do
  case "$1" in
    --so-revisar) SO_REVISAR=1 ;;
    --so-treino)  SO_TREINO=1 ;;          # pula 1–4 (revisão já feita)
    --lambdas)    LAMBDAS="$2"; shift ;;  # ex.: --lambdas "0.15 0.05 0" — um modelo por λ_op
    *) echo "opção desconhecida: $1"; exit 1 ;;
  esac
  shift
done
tag() { echo "l$(echo "$1" | tr -d '.')"; }   # 0.15 -> l015, 0 -> l0, 0.05 -> l005
for L in $LAMBDAS; do [[ "$L" =~ ^[0-9]+([.][0-9]+)?$ ]] || { echo "λ_op inválido: $L"; exit 1; }; done
case "$(hostname)" in BOOK-H6JGR19NR1*|book-h6jgr19nr1*) ;; *) echo "rode na BOOK (aqui é $(hostname))"; exit 1 ;; esac
[ "$(id -u)" = 0 ] && { echo "rode como pedro, sem sudo"; exit 1; }

PY=".venv/bin/python"; export PYTHONPATH="$PWD"
MAQS="mint35:192.168.0.35 pc4:192.168.0.6"
RAIZES="runs_v3 $HOME/espelho_v3/mint35/runs_v3 $HOME/espelho_v3/pc4/runs_v3"
GEMEOS="runs_v3_gemeos $HOME/espelho_v3/mint35/runs_v3_gemeos $HOME/espelho_v3/pc4/runs_v3_gemeos"
GAL="ra247334@galactus"; GAL_REPO="coord-seg-sla-v2"; GAL_PY="\$HOME/venv-dt/bin/python"
SSH_GAL=(-o ControlMaster=auto -o ControlPath=/tmp/galactus-%r@%h -o ControlPersist=60m -o ServerAliveInterval=30 -J meta-galactus)
exec > >(tee -a treino_v3.txt) 2>&1
echo "########## treino_v3 $(date)"

if [ "$SO_TREINO" = 0 ]; then
echo "========== 1. CÓPIA das pastas pronto/"
if pgrep -f "[s]cripts.schedule --queue" >/dev/null; then echo "PARE: a coleta ainda está rodando nesta máquina"; exit 1; fi
for P in $MAQS; do
  M=${P%%:*}; IP=${P#*:}; mkdir -p ~/espelho_v3/$M; echo "copiando $M..."
  rsync -a --prune-empty-dirs --exclude='.pending-*' --include='*/' --include='**/pronto/***' --exclude='*' \
      pedro@$IP:coord-seg-sla-v2/runs_v3 pedro@$IP:coord-seg-sla-v2/runs_v3_gemeos ~/espelho_v3/$M/ \
    || { echo "PARE: cópia de $M falhou"; exit 1; }
done

echo "========== 2. REVISÃO DOS DADOS"
$PY scripts/validar_coleta.py $RAIZES --split configs/split_v3.json --reps 3
[ $? -eq 0 ] || { echo "PARE: dados REPROVADOS — me mande esta saída antes de treinar"; exit 1; }

echo "========== 3. APRENDIBILIDADE (só treino; informativo)"
$PY scripts/aprendibilidade.py $RAIZES --politica mixture --split configs/split_v3.json --chave train --gemeos $GEMEOS

echo "========== 4. REFERÊNCIA (resultados anteriores: dados antigos, medição antiga, cenários de teste antigos)"
for d in dt_best2 dt_iter2 dt_iter2_top3; do
  [ -f "$d/history.json" ] && $PY -c "import json,sys; h=json.load(open(sys.argv[1]))['history']; b=min(h,key=lambda e:e.get('val_loss',9e9)); print(f'   {sys.argv[2]}: {len(h)} épocas, melhor val_loss {b.get(\"val_loss\",float(\"nan\")):.4f}, val_top1 {b.get(\"val_top1\",float(\"nan\")):.3f}')" "$d/history.json" "$d"
done
if ls -d ~/val_junto/*/ >/dev/null 2>&1; then
  $PY scripts/comparar_pareado.py ~/val_junto/* --base mixture 2>&1 | head -n 60
else
  echo "   (~/val_junto não encontrado nesta máquina)"
fi
[ "$SO_REVISAR" = 1 ] && { echo "--so-revisar: parei antes do treino"; exit 0; }
fi

echo "========== 5. TREINO NO GALACTUS (só os cenários de treino; λ_op: $LAMBDAS)"
rm -rf ~/dados_v3_treino
$PY - $RAIZES <<'EOF' || exit 1
import json, re, shutil, sys
from pathlib import Path
treino = set(json.load(open("configs/split_v3.json"))["train"])
RUN = re.compile(r"^(?P<sid>[^-/]+)-(00|A0|AD)-")
dest, n = Path.home() / "dados_v3_treino", 0
for i, raiz in enumerate(map(Path, sys.argv[1:])):
    for pronto in raiz.glob("w*/*/pronto"):
        m = RUN.match(pronto.parent.name)
        if m and m["sid"] in treino:
            alvo = dest / f"m{i}" / pronto.parent.parent.name / pronto.parent.name / "pronto"
            alvo.mkdir(parents=True)
            for f in ("manifest.json", "steps.csv"):
                shutil.copy2(pronto / f, alvo / f)
            n += 1
print(f"   {n} runs de treino separados em {dest} (validação e teste ficaram de fora)")
EOF
git fetch -q origin feat/v2-extracao-features-acoes && git archive FETCH_HEAD coord_seg_sla scripts configs > /tmp/codigo_v3.tar || exit 1
ssh "${SSH_GAL[@]}" $GAL "mkdir -p $GAL_REPO && rm -rf $GAL_REPO/dados_v3_treino" || { echo "PARE: não conectou no galactus"; exit 1; }
scp -q "${SSH_GAL[@]}" /tmp/codigo_v3.tar $GAL:/tmp/codigo_v3.tar || exit 1
rsync -a -e "ssh ${SSH_GAL[*]}" ~/dados_v3_treino $GAL:$GAL_REPO/ || { echo "PARE: envio dos dados falhou"; exit 1; }
ssh "${SSH_GAL[@]}" $GAL "cd $GAL_REPO && tar xf /tmp/codigo_v3.tar" || exit 1
MODELOS=""
for L in $LAMBDAS; do
  T=$(tag "$L"); echo "---------- λ_op = $L  ->  dt_v3_$T"
  ssh "${SSH_GAL[@]}" $GAL "cd $GAL_REPO && rm -rf dt_v3_$T && \
      PYTHONPATH=\$PWD $GAL_PY -m scripts.train_offline dados_v3_treino --mode dt --epochs 50 --patience 8 \
        --lam-op $L --split configs/split_v3.json --val-de-treino 0.1 --output dt_v3_$T" \
    || { echo "PARE: treino com λ_op=$L falhou"; exit 1; }
  MODELOS="$MODELOS $T"
done

echo "========== 6. MODELO PARA AS MÁQUINAS DA VALIDAÇÃO"
DIRS=""
for T in $MODELOS; do
  rm -rf dt_v3_$T
  rsync -a -e "ssh ${SSH_GAL[*]}" $GAL:$GAL_REPO/dt_v3_$T ./ || { echo "PARE: não trouxe dt_v3_$T"; exit 1; }
  DIRS="$DIRS dt_v3_$T"
done
echo $MODELOS > validacao_v3.modelos        # a validação roda estes modelos (p90 e p95 de cada)
F="scripts/rollout_dt.py scripts/validacao_v3.sh scripts/schedule.py configs/val_v3_maquinas.json configs/step_timing_v3.yaml configs/split_v3.json"
git archive FETCH_HEAD $F | tar x && tar cf /tmp/val_v3.tar $F $DIRS validacao_v3.modelos
for P in $MAQS; do
  IP=${P#*:}
  scp -q /tmp/val_v3.tar pedro@$IP:/tmp/ && ssh pedro@$IP "cd ~/coord-seg-sla-v2 && rm -rf $DIRS && tar xf /tmp/val_v3.tar" \
    && echo "   ${P%%:*}: modelos e código copiados" || echo "   ${P%%:*}: FALHOU a cópia"
done
for T in $MODELOS; do
  echo "   dt_v3_$T: $($PY -c "import json;r=json.load(open('dt_v3_$T/rtg.json'));print(f\"λ_op={r['lam_op']}  p90={r['p90']:+.3f}  p95={r['p95']:+.3f}\")")"
done
echo "PRONTO. Agora dispare a validação nas três máquinas (a mesma linha em cada uma)."
