"""Publica o controle 00 e as variantes pareadas A0 e AD por repetição.

Com --gemeos-frac F (> 0), uma fração F dos cenários — sorteada pelo id do cenário, antes de qualquer
resultado — ganha GÊMEOS DE CONTROLE: o 00 e o A0 rodados de novo, idênticos (mesma semente), numa raiz
separada (<output>_gemeos). A diferença entre os gêmeos mede o ruído da medição durante a coleta.
"""

import argparse
import hashlib
import os
from pathlib import Path

import yaml

from scripts.export_results import export_results
from coord_seg_sla import ROOT
from coord_seg_sla.experiments.collector import clean_reference, collect
from coord_seg_sla.experiments.scenarios import bank
from coord_seg_sla.net.instance import Instance

def is_controle(sid, frac):
    """Sorteio determinístico pelo id: ~frac dos cenários, independente do comportamento deles."""
    if frac <= 0:
        return False
    sorteio = int(hashlib.sha256(f"{sid}|gemeo-de-controle".encode()).hexdigest()[:8], 16) / 2 ** 32
    return sorteio < frac


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker-global-id", type=int, default=0)
    parser.add_argument("--num-workers-global", type=int, default=1)
    parser.add_argument("--instance", type=int, default=0)
    parser.add_argument("--scenarios", type=Path, default=ROOT / "configs/scenarios.yaml")
    parser.add_argument("--timing", type=Path, default=ROOT / "configs/step_timing.yaml")
    parser.add_argument("--cfg", required=True, help="caminho do snort.lua")
    parser.add_argument("--output", type=Path, default=ROOT / "runs")
    parser.add_argument("--results-destination", default=os.environ.get("RESULTS_DESTINATION"),
                        help="diretório remoto para receber os registros publicados")
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument(
        "--limit", type=int, help="processa só os N primeiros cenários (para cronometrar poucos casos)"
    )
    parser.add_argument("--gemeos-frac", type=float, default=0.0,
                        help="fração dos cenários com gêmeos de controle do 00 e do A0 (padrão 0 = nenhum)")
    parser.add_argument("--gemeos-output", type=Path, default=None,
                        help="raiz dos gêmeos de controle (padrão: <output>_gemeos)")
    args = parser.parse_args()
    if not 0 <= args.worker_global_id < args.num_workers_global or args.repetitions < 1:
        parser.error("Partição ou repetições inválidas")
    if not 0.0 <= args.gemeos_frac <= 1.0:
        parser.error("--gemeos-frac deve estar em [0, 1]")
    gemeos_root = args.gemeos_output or args.output.parent / f"{args.output.name}_gemeos"

    timing = yaml.safe_load(args.timing.read_text())
    instance = Instance(args.instance)
    processed = 0
    for index, scenario in enumerate(bank(args.scenarios)):
        if index % args.num_workers_global != args.worker_global_id:
            continue
        if args.limit is not None and processed >= args.limit:
            break
        processed += 1
        published = []
        # 00 (controle limpo) e A0 (ataque sem defesa) rodam UMA vez (rep 0):
        # a politica "nothing" nao decide, entao repetir so captura ruido de ambiente.
        clean, calibrated = clean_reference(
            args.output, instance, scenario, timing, args.cfg, 0
        )
        published.append(clean)
        print(clean)
        folder = collect(args.output, instance, calibrated, timing, args.cfg,
                         "nothing", 0, attack=True)
        published.append(folder)
        print(folder)
        # gêmeos de controle: o mesmo 00 e o mesmo A0 de novo, logo em seguida (mesma máquina, mesma hora)
        if is_controle(scenario["id"], args.gemeos_frac):
            g_clean, g_cal = clean_reference(gemeos_root, instance, scenario, timing, args.cfg, 0)
            print(g_clean)
            print(collect(gemeos_root, instance, g_cal, timing, args.cfg, "nothing", 0, attack=True))
        # AD (mixture) roda --repetitions vezes: cada run decide diferente
        # (o seed da politica inclui a repeticao), logo sao trajetorias distintas.
        for repetition in range(args.repetitions):
            folder = collect(args.output, instance, calibrated, timing, args.cfg,
                             "mixture", repetition, attack=True)
            published.append(folder)
            print(folder)
        if args.results_destination:
            export_results(published, args.results_destination)


if __name__ == "__main__":
    main()
