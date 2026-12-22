"""Escalonador adaptativo por tamanho.

Despacha **um cenário por processo** (`run_simulation` roda as 4 variantes
daquele cenário em sequência) e controla quantos rodam ao mesmo tempo pela
RAM. Para cada cenário estima o pico de memória a partir do nº de hosts
(`base + por_host * hosts`) e **reserva** esse valor ao lançar; só lança mais
um enquanto a soma das reservas couber na fração-alvo da RAM. Assim empacota
por tamanho: com folga roda 2 topologias grandes; quando aperta, só cabem as
pequenas e ele roda ~4 delas. Reserva por estimativa (não pela RAM livre do
instante) porque o pico de um worker só chega ~2-3 min depois do lançamento,
e vários picos simultâneos estourariam a memória.

Os ids de instância (prefixo `w{id}_` + flock) são reaproveitados quando um
job termina. Leia `MemTotal` da máquina, então auto-dimensiona o paralelismo
em cada PC (útil com máquinas de RAM diferente).

Rode sob sudo (o Mininet precisa de root); os filhos herdam root sem sudo:
    sudo .venv/bin/python -m scripts.schedule --cfg /usr/local/etc/snort/snort.lua
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path

from coord_seg_sla import ROOT
from coord_seg_sla.experiments.scenarios import bank


def _meminfo_mb(field):
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith(field + ":"):
            return int(line.split()[1]) // 1024
    raise KeyError(field)


def mem_total_mb():
    return _meminfo_mb("MemTotal")


def mem_available_mb():
    return _meminfo_mb("MemAvailable")


def host_count(scenario):
    """Hosts para a estimativa de RAM. O v2 informa `ram_hosts` (clientes + switches extras)."""
    return scenario.get("ram_hosts", len(scenario["topology"]))


def estimate_mb(hosts, base, per_host, safety):
    """Pico de RAM reservado para um cenário de `hosts` hosts (MB)."""
    return int(base + per_host * hosts) + safety


def _cleanup_interfaces(worker_id):
    """Remove interfaces residuais w{id}_ de um job que terminou (sem mn -c global)."""
    subprocess.run(
        f'for i in $(ip -o link show | grep -oE "w{worker_id}_[^ @]+" | sort -u); do ip link del "$i" 2>/dev/null; done',
        shell=True,
        stderr=subprocess.DEVNULL,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenarios", type=Path, default=ROOT / "configs/scenarios.yaml")
    parser.add_argument("--timing", type=Path, default=ROOT / "configs/step_timing.yaml")
    parser.add_argument("--cfg", required=True, help="caminho do snort.lua")
    parser.add_argument("--output", type=Path, default=ROOT / "runs")
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--budget-frac", type=float, default=0.80, help="fração-alvo da RAM total")
    parser.add_argument("--os-reserve", type=int, default=900, help="MB reservados para o SO")
    parser.add_argument("--ram-base", type=int, default=250, help="MB fixos por instância")
    parser.add_argument("--ram-per-host", type=float, default=21.0, help="MB por host")
    parser.add_argument("--safety", type=int, default=200, help="MB de folga por job")
    parser.add_argument("--max-slots", type=int, default=16, help="teto de instâncias concorrentes")
    parser.add_argument("--id-base", type=int, default=0,
                        help="primeiro id de instância (w<id>_); use outra faixa se outra coleta roda na mesma máquina")
    parser.add_argument("--poll", type=float, default=3.0, help="intervalo de verificação (s)")
    parser.add_argument("--of", type=int, default=1, help="nº total de máquinas (shards)")
    parser.add_argument("--shard", type=int, default=0, help="índice desta máquina (0..of-1)")
    parser.add_argument(
        "--first", type=int, default=None,
        help="só os N primeiros cenários do banco (p.ex. o piloto do v2: --first 120)",
    )
    parser.add_argument(
       "--scenario-list",
       type=Path,
       default=None,
       help="Arquivo com os índices globais dos cenários, um por linha"
    )
    args = parser.parse_args()
    if not 0 <= args.shard < args.of:
        parser.error("--shard deve estar em 0..of-1")

    total = mem_total_mb()
    budget = int(args.budget_frac * total) - args.os_reserve  # orçamento de RAM para os jobs
    scenarios = list(bank(args.scenarios))
    num = len(scenarios)

    selected = None

    if args.scenario_list is not None:
        selected = {
           int(line.strip())
           for line in args.scenario_list.read_text().splitlines()
           if line.strip()
        }

        if any(i < 0 or i >= num for i in selected):
            parser.error("Índice de cenário inválido")

    pending = []
    for index, scenario in enumerate(scenarios):
        if args.first is not None and index >= args.first:
            break
        if selected is not None:
           if index not in selected:
              continue
        elif index % args.of != args.shard:
           continue
        hosts = host_count(scenario)
        reserve = estimate_mb(hosts, args.ram_base, args.ram_per_host, args.safety)
        pending.append({"index": index, "hosts": hosts, "reserve": reserve})
    pending.sort(key=lambda job: job["reserve"], reverse=True)  # first-fit decreasing

    print(f"RAM total={total}MB | orçamento p/ jobs={budget}MB | {num} cenários")
    free_ids = list(range(args.id_base, args.id_base + args.max_slots))
    running = []
    committed = 0
    failures = 0

    while pending or running:
        # recolhe os que terminaram
        for record in running[:]:
            if record["proc"].poll() is not None:
                running.remove(record)
                committed -= record["reserve"]
                free_ids.append(record["worker"])
                free_ids.sort()
                _cleanup_interfaces(record["worker"])
                rc = record["proc"].returncode
                if rc != 0:
                    failures += 1
                print(f"[fim] cenário {record['index']} (w{record['worker']}) "
                      f"{'ok' if rc == 0 else f'falhou({rc})'} | comprometido={committed}MB")

        # lança o que couber (maiores primeiro)
        launched = False
        for job in pending[:]:
            if not free_ids:
                break
            fits_budget = committed + job["reserve"] <= budget
            fits_live = mem_available_mb() - job["reserve"] >= total - int(args.budget_frac * total)
            if fits_budget and fits_live:
                worker = free_ids.pop(0)
                _cleanup_interfaces(worker)  # remove resíduo de run anterior antes de reusar o id
                cmd = [
                    sys.executable, "-m", "scripts.run_simulation",
                    "--instance", str(worker),
                    "--worker-global-id", str(job["index"]),
                    "--num-workers-global", str(num),
                    "--scenarios", str(args.scenarios),
                    "--timing", str(args.timing),
                    "--cfg", args.cfg,
                    "--output", str(args.output),
                    "--repetitions", str(args.repetitions),
                ]
                proc = subprocess.Popen(cmd)
                running.append({"proc": proc, "worker": worker, "reserve": job["reserve"], "index": job["index"]})
                committed += job["reserve"]
                pending.remove(job)
                launched = True
                print(f"[lança] cenário {job['index']} hosts={job['hosts']} "
                      f"reserva={job['reserve']}MB w{worker} | comprometido={committed}/{budget}MB")

        if not launched:
            time.sleep(args.poll)

    print(f"concluído: {num} cenários, {failures} falha(s)")


if __name__ == "__main__":
    main()
