"""Publica o controle 00 e as variantes pareadas A0 e AD por repetição."""

import argparse
import os
from pathlib import Path

import yaml

from scripts.export_results import export_results
from coord_seg_sla import ROOT
from coord_seg_sla.experiments.collector import clean_reference, collect
from coord_seg_sla.experiments.scenarios import bank
from coord_seg_sla.net.instance import Instance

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
    args = parser.parse_args()
    if not 0 <= args.worker_global_id < args.num_workers_global or args.repetitions < 1:
        parser.error("Partição ou repetições inválidas")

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
