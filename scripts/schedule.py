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
import os
import re
import shlex
import socket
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


ORFAOS = re.compile(r"coord_seg_sla/net/probe\.py|\bITGSend\b|\bITGRecv\b|\bhping3\b|\bab -q\b|\bsnort\b|\bdumpcap\b")


def orfaos(ps_saida, idade_min=120):
    """PIDs de processos de simulação ÓRFÃOS (pai = 1) com mais de `idade_min` s: sobram quando uma
    simulação é derrubada no meio (o gerador de tráfego/ataque e a sonda continuam girando a CPU).
    Os processos de uma simulação viva têm como pai o run_simulation ou o shell do host, nunca o 1."""
    out = []
    for linha in ps_saida.splitlines():
        partes = linha.split(None, 3)
        if len(partes) < 4 or not partes[0].isdigit():
            continue
        pid, ppid, idade, cmd = partes
        if ppid == "1" and idade.isdigit() and int(idade) > idade_min and ORFAOS.search(cmd):
            out.append(int(pid))
    return out


def _matar_orfaos():
    r = subprocess.run(["ps", "-eo", "pid=,ppid=,etimes=,args="], capture_output=True, text=True)
    pids = orfaos(r.stdout)
    for pid in pids:
        try:
            os.kill(pid, 9)
        except OSError:
            pass
    if pids:
        print(f"[limpeza] {len(pids)} processo(s) órfão(s) de simulações derrubadas encerrado(s)", flush=True)


def start_job(args, index, num, worker):
    """Dispara `scripts.run_simulation` para o cenário `index` com a instância `worker`."""
    cmd = [
        sys.executable, "-m", "scripts.run_simulation",
        "--instance", str(worker),
        "--worker-global-id", str(index),
        "--num-workers-global", str(num),
        "--scenarios", str(args.scenarios),
        "--timing", str(args.timing),
        "--cfg", args.cfg,
        "--output", str(args.output),
        "--repetitions", str(args.repetitions),
    ]
    if getattr(args, "gemeos_frac", 0):
        cmd += ["--gemeos-frac", str(args.gemeos_frac)]
    if getattr(args, "refazer_cpu_max", None) is not None:
        cmd += ["--refazer-cpu-max", str(args.refazer_cpu_max),
                "--refazer-cpu-limite", str(getattr(args, "refazer_cpu_limite", 0.2))]
    return subprocess.Popen(cmd)


class QueueError(RuntimeError):
    pass


class RemoteQueue:
    """Cliente da fila central (`scripts.queue_v2`): `user@host:/repo` por SSH ou `local:/repo`.

    Sob sudo, os comandos rodam como o usuário original (`SUDO_USER`): é ele quem tem as chaves SSH
    e é dono do `queue.json`. O SSH precisa ser sem senha (chave sem passphrase).
    """

    def __init__(self, spec, queue_dir="queue_v2"):
        self.target, _, self.repo = spec.partition(":")
        self.queue_dir = str(queue_dir)
        user = os.environ.get("SUDO_USER") if os.geteuid() == 0 else None
        self.drop = ["sudo", "-u", user] if user else []

    def call(self, *words):
        words = [str(word) for word in words] + ["--dir", self.queue_dir]
        if self.target == "local":
            cmd = self.drop + [sys.executable, "-m", "scripts.queue_v2", *words]
            result = subprocess.run(cmd, cwd=self.repo, capture_output=True, text=True)
        else:
            remote = f"cd {shlex.quote(self.repo)} && .venv/bin/python -m scripts.queue_v2 {shlex.join(words)}"
            ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "ControlMaster=auto",
                   "-o", "ControlPath=/tmp/qcm-%C", "-o", "ControlPersist=120", self.target, remote]
            result = subprocess.run(self.drop + ssh, capture_output=True, text=True)
        if result.returncode:
            raise QueueError(result.stderr.strip() or f"código {result.returncode}")
        return result.stdout.strip()


def teto_slots(args):
    """Simulações simultâneas permitidas AGORA: o nº em --slots-arquivo, se existir (o vigia da v4 pode baixá-lo
    durante a coleta), senão --max-slots. Nunca passa de --max-slots; baixar não mata o que já está rodando:
    só deixa de lançar até caber."""
    arquivo = getattr(args, "slots_arquivo", None)
    if arquivo:
        try:
            return max(1, min(args.max_slots, int(Path(arquivo).read_text().strip())))
        except (OSError, ValueError):
            pass
    return args.max_slots


def run_queue(args, scenarios, total, budget):
    """Modo fila: pega o próximo cenário que cabe sempre que há vaga. Devolve nº de falhas."""
    queue = RemoteQueue(args.queue, getattr(args, "queue_dir", "queue_v2"))
    name = args.worker_name or socket.gethostname()
    num = len(scenarios)
    print(f"RAM total={total}MB | orçamento p/ jobs={budget}MB | fila {args.queue} | máquina {name}")
    print("liberando reservas antigas desta máquina:", queue.call("release", "--worker", name))
    cost = ["--base", args.ram_base, "--per-host", args.ram_per_host, "--safety", args.safety,
            "--prefer", getattr(args, "claim_order", "large")]
    if getattr(args, "tamanho", None):
        cost += ["--tamanho", args.tamanho]
    free_ids = list(range(args.id_base, args.id_base + args.max_slots))
    running, committed, failures, errors, waits, exhausted = [], 0, 0, 0, 0, False
    # gêmeos iniciais: os primeiros cenários desta máquina ganham gêmeos de controle (alarme cedo de ruído)
    iniciais = getattr(args, "gemeos_iniciais", 0) or 0
    feitos = len(list(Path(args.output).parent.glob(f"{Path(args.output).name}_gemeos/w*/*-A0-*-r0/pronto")))
    while running or not exhausted:
        for record in running[:]:
            if record["proc"].poll() is None:
                continue
            running.remove(record)
            committed -= record["reserve"]
            free_ids.append(record["worker"])
            free_ids.sort()
            _cleanup_interfaces(record["worker"])
            ok = record["proc"].returncode == 0
            failures += not ok
            status = "ok" if ok else "falhou(" + str(record["proc"].returncode) + ")"
            print(f"[fim] cenário {record['index']} (w{record['worker']}) {status} | comprometido={committed}MB")
            for attempt in range(5):         # o resultado precisa chegar à fila
                try:
                    queue.call("done" if ok else "fail", record["index"])
                    break
                except QueueError as error:
                    print("aviso: fila inacessível ao registrar o fim:", error)
                    time.sleep(args.poll)
        launched = False
        while free_ids and not exhausted and len(running) < teto_slots(args):
            live = mem_available_mb() - (total - int(args.budget_frac * total))
            left = max(0, min(budget - committed, live))
            try:
                answer = queue.call("claim", "--worker", name, "--budget", left, *cost).split()
                errors = 0
            except QueueError as error:
                errors += 1
                print(f"aviso: fila inacessível ({errors}/10):", error)
                if errors >= 10:
                    raise
                break
            if answer[0] == "ok":
                waits, index = 0, int(answer[1])
                hosts = host_count(scenarios[index])
                reserve = estimate_mb(hosts, args.ram_base, args.ram_per_host, args.safety)
                worker = free_ids.pop(0)
                _cleanup_interfaces(worker)
                _matar_orfaos()
                job_args = args
                if feitos < iniciais:
                    feitos += 1
                    job_args = argparse.Namespace(**{**vars(args), "gemeos_frac": 1.0})
                    print(f"[gêmeos] cenário {index} com gêmeos de controle ({feitos}/{iniciais} iniciais)")
                running.append({"proc": start_job(job_args, index, num, worker), "worker": worker,
                                "reserve": reserve, "index": index})
                committed += reserve
                launched = True
                print(f"[lança] cenário {index} hosts={hosts} reserva={reserve}MB w{worker} "
                      f"| comprometido={committed}/{budget}MB")
            elif answer[0] == "none":
                exhausted = True
            else:                            # 'wait': há trabalho, mas nada cabe agora
                waits = waits + 1 if not running else 0
                if args.wait:                # persiste: espera a RAM liberar (um job por vez quando apertar)
                    if waits and waits % 20 == 0:
                        print("nada cabe agora; aguardando RAM liberar (--wait)...")
                elif waits >= 20:            # parado e sem nada rodando: o resto não cabe aqui
                    print("o que sobrou na fila não cabe nesta máquina; encerrando")
                    exhausted = True
                break
        if not launched:
            time.sleep(args.poll)
    print(f"concluído nesta máquina: {failures} falha(s)")
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenarios", type=Path, default=ROOT / "configs/scenarios.yaml")
    parser.add_argument("--timing", type=Path, default=ROOT / "configs/step_timing.yaml")
    parser.add_argument("--cfg", required=True, help="caminho do snort.lua")
    parser.add_argument("--output", type=Path, default=ROOT / "runs")
    parser.add_argument("--repetitions", type=int, default=3,
                        help="repetições por cenário: produz 00×R, A0×R, AD×R (padrão 3 = 9 execuções)")
    parser.add_argument("--budget-frac", type=float, default=0.80, help="fração-alvo da RAM total")
    parser.add_argument("--os-reserve", type=int, default=900, help="MB reservados para o SO")
    parser.add_argument("--ram-base", type=int, default=250, help="MB fixos por instância")
    parser.add_argument("--ram-per-host", type=float, default=21.0, help="MB por host")
    parser.add_argument("--safety", type=int, default=200, help="MB de folga por job")
    parser.add_argument("--claim-order", choices=("large", "small"), default="large",
                        help="large: pega o maior job que cabe; small: o menor (use nas máquinas de pouca RAM, ex. a de 3.5GB)")
    parser.add_argument("--tamanho", choices=("small", "large"), default=None,
                        help="modo fila: só pega cenários desse porte (strata.size)")
    parser.add_argument("--max-slots", type=int, default=16, help="teto de instâncias concorrentes")
    parser.add_argument("--slots-arquivo", default=None,
                        help="arquivo com o nº de simulações simultâneas, relido a cada vaga (pode baixar durante a coleta)")
    parser.add_argument("--id-base", type=int, default=0,
                        help="primeiro id de instância (w<id>_); use outra faixa se outra coleta roda na mesma máquina")
    parser.add_argument("--poll", type=float, default=3.0, help="intervalo de verificação (s)")
    parser.add_argument("--wait", action="store_true",
                        help="em vez de encerrar quando nada cabe na RAM, continua esperando a RAM liberar (modo fila)")
    parser.add_argument("--of", type=int, default=1, help="nº total de máquinas (shards)")
    parser.add_argument("--shard", type=int, default=0, help="índice desta máquina (0..of-1)")
    parser.add_argument(
        "--queue", default=None,
        help="fila compartilhada (scripts.queue_v2): 'user@host:/caminho/do/repo' ou 'local:/caminho/do/repo'; "
             "ignora --shard/--of/--first/--scenario-list",
    )
    parser.add_argument("--worker-name", default=None, help="nome desta máquina na fila (padrão: hostname)")
    parser.add_argument("--queue-dir", default="queue_v2",
                        help="pasta da fila na central (padrão queue_v2; a coleta v3 usa queue_v3)")
    parser.add_argument("--gemeos-frac", type=float, default=0.0,
                        help="repassado ao run_simulation: fração dos cenários com gêmeos de controle")
    parser.add_argument("--refazer-cpu-max", type=int, default=None,
                        help="repassado ao run_simulation: refaz até N vezes runs com a CPU estourada")
    parser.add_argument("--refazer-cpu-limite", type=float, default=0.2)
    parser.add_argument("--gemeos-iniciais", type=int, default=0,
                        help="os N primeiros cenários desta máquina ganham gêmeos de controle (alarme cedo)")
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
    if not args.queue and not 0 <= args.shard < args.of:
        parser.error("--shard deve estar em 0..of-1")

    total = mem_total_mb()
    budget = int(args.budget_frac * total) - args.os_reserve  # orçamento de RAM para os jobs
    scenarios = list(bank(args.scenarios))
    num = len(scenarios)

    if args.queue:
        run_queue(args, scenarios, total, budget)
        return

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
                _cleanup_interfaces(worker)
                _matar_orfaos()  # remove resíduo de run anterior antes de reusar o id
                proc = start_job(args, job["index"], num, worker)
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
