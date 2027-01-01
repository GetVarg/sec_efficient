"""Rollout: roda o DT (ou BC) como decision engine nos cenários reservados de teste.

Para cada cenário de teste (não coletado), publica:
  - 00  (controle limpo, calibra o SLA),
  - A0  (ataque sem defesa, o contrafactual para o retorno relativo),
  - DT  (ataque + decisão do modelo), `--repetitions` vezes (com `--epsilon` para ε-greedy).

Paralelize entre máquinas como no run_simulation: cada worker pega uma fatia
(`--worker-global-id` / `--num-workers-global`). Precisa de Mininet/OVS (roda na
BOOK/mint35, não no galactus). O model.pt treinado é copiado para a máquina.

Validação pareada (vários modelos + o AD original, contra o MESMO 00/A0 por cenário):
    --modelo NOME=CAMINHO@RTG (repetível) roda cada modelo como `AD-<NOME>`; --politica mixture
    (repetível) roda também a política de coleta, `--reps-politica` vezes. O 00/A0 do cenário é
    gerado uma vez e reaproveitado por todos — a comparação entre modelos fica pareada.

Uso (um worker):
    PYTHONPATH="$PWD" python scripts/rollout_dt.py --cfg /usr/local/etc/snort/snort.lua \
        --scenarios configs/scenarios_v2.yaml --model dt_iter1/model.pt \
        --test-ids test_ids.json --rtg 0.42 --output runs_dt --limit 1
"""
import argparse
import json
from pathlib import Path

import yaml

from coord_seg_sla import ROOT
from coord_seg_sla.experiments.collector import clean_reference, collect
from coord_seg_sla.experiments.scenarios import bank
from coord_seg_sla.net.instance import Instance
from coord_seg_sla.learning.decision_engine import load_model, DTPolicy
from scripts.schedule import _matar_orfaos


def _nome_valido(nome):
    # o nome entra no nome da pasta `<id>-AD-<nome>-r<k>`, que o eval_rollout separa por "-"
    if not nome or "-" in nome or "/" in nome or nome == "nothing":
        raise ValueError(f"nome inválido: {nome!r} (sem '-' nem '/', e não 'nothing')")
    return nome


def parse_modelo(spec):
    """'dt_iter2=dt_iter2/model.pt@0.61' -> ('dt_iter2', 'dt_iter2/model.pt', 0.61)."""
    nome, sep, resto = spec.partition("=")
    caminho, sep2, rtg = resto.rpartition("@")
    if not sep or not sep2 or not caminho:
        raise ValueError(f"--modelo espera NOME=CAMINHO@RTG, veio {spec!r}")
    try:
        valor = float(rtg)
    except ValueError:
        raise ValueError(f"RTG não numérico em {spec!r}") from None
    return _nome_valido(nome), caminho, valor


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--worker-global-id", type=int, default=0)
    p.add_argument("--num-workers-global", type=int, default=1)
    p.add_argument("--instance", type=int, default=0)
    p.add_argument("--scenarios", type=Path, default=ROOT / "configs/scenarios_v2.yaml")
    p.add_argument("--timing", type=Path, default=ROOT / "configs/step_timing.yaml")
    p.add_argument("--cfg", required=True, help="caminho do snort.lua")
    p.add_argument("--output", type=Path, default=ROOT / "runs_dt")
    p.add_argument("--model", help="model.pt treinado (dt_iter1/model.pt); ou use --modelo")
    p.add_argument("--test-ids", type=Path, help="test_ids.json do reservar_teste (formato antigo)")
    p.add_argument("--ids", type=Path, help="JSON com listas de cenários (ex.: configs/val_v3_maquinas.json)")
    p.add_argument("--chave", help="com --ids: a lista a usar (ex.: book, pc4, mint35, val)")
    p.add_argument("--rtg", type=float, help="retorno-alvo (um percentil dos retornos de treino)")
    p.add_argument("--modelo", action="append", default=[], metavar="NOME=CAMINHO@RTG",
                   help="modelo a rodar como AD-<NOME> (repetível); substitui --model/--rtg")
    p.add_argument("--politica", action="append", default=[],
                   help="política de coleta a rodar também (ex.: mixture), como AD-<nome> (repetível)")
    p.add_argument("--reps-politica", type=int, default=3, help="repetições de cada --politica")
    p.add_argument("--mode", choices=["dt", "bc"], default="dt", help="dt condiciona no RTG; bc não")
    p.add_argument("--repetitions", type=int, default=1)
    p.add_argument("--epsilon", type=float, default=0.0,
                   help="prob. de ação aleatória na geração (ε-greedy; 0 = só DT)")
    p.add_argument("--limit", type=int, help="processa só os N primeiros (para debugar poucos casos)")
    args = p.parse_args()
    if (args.test_ids is None) == (args.ids is None) or (args.ids is not None and not args.chave):
        p.error("passe --test-ids, ou --ids com --chave")
    if (not 0 <= args.worker_global_id < args.num_workers_global
            or args.repetitions < 1 or not 0.0 <= args.epsilon <= 1.0):
        p.error("Partição, repetições ou epsilon inválidos")
    try:
        specs = [parse_modelo(m) for m in args.modelo]
        if not specs:
            if args.model is None or args.rtg is None:
                raise ValueError("passe --model e --rtg, ou um ou mais --modelo")
            specs = [(args.mode, args.model, args.rtg)]
        nomes = [n for n, _, _ in specs] + list(args.politica)
        for nome in args.politica:
            _nome_valido(nome)
        if len(set(nomes)) != len(nomes):
            raise ValueError(f"nomes repetidos: {nomes}")
    except ValueError as error:
        p.error(str(error))

    timing = yaml.safe_load(args.timing.read_text())
    instance = Instance(args.instance)
    models = [(nome, load_model(caminho, device="cpu"), rtg) for nome, caminho, rtg in specs]
    test_ids = (set(json.loads(args.test_ids.read_text())["test_ids"]) if args.test_ids
                else set(json.loads(args.ids.read_text())[args.chave]))
    print(f"{len(test_ids)} cenários a rodar", flush=True)
    conditioned = args.mode == "dt"

    processed = 0
    for index, scenario in enumerate(bank(args.scenarios)):
        if scenario["id"] not in test_ids:
            continue
        if index % args.num_workers_global != args.worker_global_id:
            continue
        if args.limit is not None and processed >= args.limit:
            break
        processed += 1
        _matar_orfaos()   # sobras de uma simulação derrubada antes (o laço de reinício retoma daqui)
        # 00 (calibra o SLA) e A0 (contrafactual):
        clean, calibrated = clean_reference(args.output, instance, scenario, timing, args.cfg, 0)
        print(clean)
        a0 = collect(args.output, instance, calibrated, timing, args.cfg, "nothing", 0, attack=True)
        print(a0)
        # DT/BC como decision engine (cada modelo com o seu nome, contra o mesmo A0):
        for nome, model, rtg in models:
            for repetition in range(args.repetitions):
                agent = DTPolicy(model, calibrated, target_return=rtg, conditioned=conditioned,
                                 epsilon=args.epsilon, seed=index * 1000 + repetition)
                folder = collect(args.output, instance, calibrated, timing, args.cfg,
                                 nome, repetition, attack=True, agent=agent)
                print(folder)
        # políticas de coleta (o "AD original"), mesmo 00/A0:
        for nome in args.politica:
            for repetition in range(args.reps_politica):
                print(collect(args.output, instance, calibrated, timing, args.cfg,
                              nome, repetition, attack=True))


if __name__ == "__main__":
    main()
