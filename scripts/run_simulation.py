"""Publica o controle 00 e as variantes pareadas A0 e AD por repetição.

Com --gemeos-frac F (> 0), uma fração F dos cenários — sorteada pelo id do cenário, antes de qualquer
resultado — ganha GÊMEOS DE CONTROLE: o 00 e o A0 rodados de novo, idênticos (mesma semente), numa raiz
separada (<output>_gemeos). A diferença entre os gêmeos mede o ruído da medição durante a coleta.
"""

import argparse
import csv
import hashlib
import json
import os
import shutil
import time
from pathlib import Path

import yaml

from scripts.export_results import export_results
from coord_seg_sla import ROOT
from coord_seg_sla.experiments.collector import clean_reference, collect
from coord_seg_sla.experiments.scenarios import bank
from coord_seg_sla.net.instance import Instance

def sobrecarga(pronto):
    """Fração das janelas medidas com carga da máquina (média de 1 min) acima do nº de núcleos.

    None se o run não gravou a carga (runs antigos)."""
    try:
        with (Path(pronto) / "steps.csv").open(encoding="utf8", newline="") as f:
            res = [json.loads(r["resources"]) for r in csv.DictReader(f)]
    except (OSError, ValueError, KeyError):
        return None
    v = [r["load1"] / r["cpus"] for r in res if r.get("load1") is not None and r.get("cpus")]
    return sum(x > 1 for x in v) / len(v) if v else None


def esperar_carga(frac=0.8, max_s=120, dormir=time.sleep, carga=None, nucleos=None):
    """Antes de refazer, espera a carga da máquina baixar (até `max_s`): a média de 1 min demora a cair."""
    carga = carga or (lambda: os.getloadavg()[0])
    nucleos = nucleos or os.cpu_count() or 1
    inicio = time.monotonic()
    while carga() > frac * nucleos and time.monotonic() - inicio < max_s:
        dormir(5)


def com_cpu_ok(executar, raiz, limite, maximo, log=print, esperar=esperar_carga):
    """Roda `executar` (um run); se mais de `limite` das janelas tiveram a CPU estourada, guarda o run
    em <raiz>_descartados_cpu/ e refaz (mesma semente), até `maximo` vezes. A última tentativa fica,
    mesmo estourada (a carga continua gravada em cada janela para a análise)."""
    if maximo <= 0:                       # desligado: exatamente como antes
        return executar()
    raiz = Path(raiz)
    for tentativa in range(maximo + 1):
        res = executar()
        if res is None:
            return res
        pronto = Path(res[0] if isinstance(res, tuple) else res)
        frac = sobrecarga(pronto)
        if frac is None or frac <= limite or tentativa == maximo:
            if tentativa:
                (pronto.parent / "refeito_cpu.json").write_text(json.dumps(dict(
                    tentativas=tentativa + 1, sobrecarga_final=frac)))
            return res
        destino = raiz.parent / f"{raiz.name}_descartados_cpu" / f"{pronto.parent.name}-t{tentativa}"
        destino.parent.mkdir(parents=True, exist_ok=True)
        if destino.exists():
            shutil.rmtree(destino)
        shutil.move(str(pronto.parent), str(destino))
        log(f"[cpu] {pronto.parent.name}: {frac:.0%} das janelas com CPU estourada — refazendo "
            f"({tentativa + 1}/{maximo})", flush=True)
        esperar()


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
    parser.add_argument("--a0-reps", type=int, default=1,
                        help="A0 das repetições 0..N−1 (cada um com a semente de tráfego da sua rep, para "
                             "parear com o AD da mesma rep). Padrão 1: só o A0 da rep 0, como sempre")
    parser.add_argument("--gemeos-frac", type=float, default=0.0,
                        help="fração dos cenários com gêmeos de controle do 00 e do A0 (padrão 0 = nenhum)")
    parser.add_argument("--refazer-cpu-max", type=int, default=1,
                        help="refaz até N vezes o run com a CPU estourada em muitas janelas (padrão 1; 0 = nunca)")
    parser.add_argument("--refazer-cpu-limite", type=float, default=0.2,
                        help="fração de janelas com carga > núcleos acima da qual o run é refeito (padrão 0,2)")
    parser.add_argument("--gemeos-output", type=Path, default=None,
                        help="raiz dos gêmeos de controle (padrão: <output>_gemeos)")
    args = parser.parse_args()
    if not 0 <= args.worker_global_id < args.num_workers_global or args.repetitions < 1 or args.a0_reps < 1:
        parser.error("Partição ou repetições inválidas")
    if not 0.0 <= args.gemeos_frac <= 1.0:
        parser.error("--gemeos-frac deve estar em [0, 1]")
    gemeos_root = args.gemeos_output or args.output.parent / f"{args.output.name}_gemeos"

    timing = yaml.safe_load(args.timing.read_text())
    instance = Instance(args.instance)

    def cpu(raiz, executar):
        return com_cpu_ok(executar, raiz, args.refazer_cpu_limite, args.refazer_cpu_max)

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
        clean, calibrated = cpu(args.output, lambda: clean_reference(
            args.output, instance, scenario, timing, args.cfg, 0
        ))
        published.append(clean)
        print(clean)
        folder = cpu(args.output, lambda: collect(args.output, instance, calibrated, timing, args.cfg,
                                                  "nothing", 0, attack=True))
        published.append(folder)
        print(folder)
        # gêmeos de controle: o mesmo 00 e o mesmo A0 de novo, logo em seguida (mesma máquina, mesma hora)
        if is_controle(scenario["id"], args.gemeos_frac):
            g_clean, g_cal = cpu(gemeos_root, lambda: clean_reference(gemeos_root, instance, scenario, timing,
                                                                      args.cfg, 0))
            print(g_clean)
            print(cpu(gemeos_root, lambda: collect(gemeos_root, instance, g_cal, timing, args.cfg, "nothing", 0,
                                                   attack=True)))
        # AD (mixture) roda --repetitions vezes: cada run decide diferente
        # (o seed da politica inclui a repeticao), logo sao trajetorias distintas.
        for repetition in range(args.repetitions):
            folder = cpu(args.output, lambda: collect(args.output, instance, calibrated, timing, args.cfg,
                                                      "mixture", repetition, attack=True))
            published.append(folder)
            print(folder)
        # A0 das outras repetições (mesma calibração do 00 da rep 0; semente de tráfego da própria rep).
        # Vem por último: um cenário já completo só ganha estes runs (os prontos não são refeitos).
        for repetition in range(1, args.a0_reps):
            folder = cpu(args.output, lambda: collect(args.output, instance, calibrated, timing, args.cfg,
                                                      "nothing", repetition, attack=True))
            published.append(folder)
            print(folder)
        if args.results_destination:
            export_results(published, args.results_destination)


if __name__ == "__main__":
    main()
