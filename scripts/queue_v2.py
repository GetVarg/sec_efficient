"""Fila de trabalho compartilhada: cada máquina pega o próximo cenário quando tem vaga.

Substitui a divisão fixa (`i mod N`): o PC mais forte naturalmente faz mais cenários e
ninguém fica parado enquanto outro termina. A fila é um JSON numa máquina (a "central"),
acessado pelas outras por SSH com `flock`; só usa a biblioteca padrão nos comandos de runtime.

Regras:
  * `claim` devolve o MAIOR cenário pendente que cabe no orçamento de RAM do pedido
    (empacotamento first-fit decreasing, como o escalonador local);
  * cenário que FALHA só pode ser retomado pela MESMA máquina (até MAX_TRIES vezes): reexecutar em
    outra máquina regera o 00 e recalibra o SLA, criando cópias A0/AD de calibrações diferentes;
  * ao iniciar, a máquina chama `release` para devolver o que tinha reservado antes de cair.

Comandos (rode na central, na raiz do repo):
    python -m scripts.queue_v2 init --scenarios configs/scenarios_v2.yaml [--first 120] [--roots runs_v2]
    python -m scripts.queue_v2 extend --scenarios configs/scenarios_v2.yaml --first 1008   # só acrescenta, não zera
    python -m scripts.queue_v2 reabrir     # concluídos voltam para a máquina que os fez (p.ex. +1 rep do AD)
    python -m scripts.queue_v2 restringir --ids configs/split_v3.json --chave train --scenarios configs/scenarios_v2.yaml
    python -m scripts.queue_v2 liberar     # desfaz o restringir (os 'fora' voltam a pendentes)
    python -m scripts.queue_v2 status
    python -m scripts.queue_v2 claim --worker W --budget MB --base 250 --per-host 21 --safety 200
    python -m scripts.queue_v2 done IDX | fail IDX | release --worker W
"""

import argparse
import fcntl
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path

MAX_TRIES = 2
VARIANTS = ("00", "A0", "AD")


def reserve(job, base, per_host, safety):
    return int(base + per_host * job["hosts"]) + safety


def init_state(costs, done=(), sizes=None):
    """`costs`: {indice: hosts}. `done`: índices já concluídos. `sizes`: {indice: 'small'|'large'} (opcional),
    o porte do cenário (strata.size), para o `claim --tamanho`."""
    jobs = {}
    for i, h in sorted(costs.items()):
        jobs[str(i)] = {"hosts": h, "state": "done" if i in set(done) else "pending", "by": None, "tries": 0}
        if sizes and sizes.get(i):
            jobs[str(i)]["size"] = sizes[i]
    return {"jobs": jobs}


def claim(state, worker, budget, base, per_host, safety, prefer="large", tamanho=None):
    """Devolve (resultado, índice): 'ok' | 'wait' (há trabalho, mas nada cabe agora) | 'none'.

    `prefer`: 'large' (padrão) devolve o MAIOR job que cabe — mantém máquinas grandes
    em cenários grandes; 'small' devolve o MENOR que cabe — para máquinas de pouca RAM
    chewarem os cenários pequenos sem disputar os médios/grandes. Desempate: menor índice.
    `tamanho`: se dado ('small'/'large'), só cenários desse porte — a pc4 e a mint35 não aguentam os grandes
    na v4 (a CPU não dá conta do ataque + Snort: janelas atrasadas 10–14 s), então só pegam os pequenos.
    """
    pool = [(int(i), j) for i, j in state["jobs"].items()
            if j["state"] == "pending"
            or (j["state"] == "failed" and j["by"] == worker and j["tries"] < MAX_TRIES)]
    if tamanho:
        pool = [(i, j) for i, j in pool if j.get("size") == tamanho]
    if not pool:
        return "none", None
    fits = [(reserve(j, base, per_host, safety), i, j) for i, j in pool
            if reserve(j, base, per_host, safety) <= budget]
    if not fits:
        return "wait", None
    if prefer == "small":
        _, index, job = min(fits, key=lambda f: (f[0], f[1]))   # menor reserva; desempate menor índice
    else:
        _, index, job = max(fits, key=lambda f: (f[0], -f[1]))  # maior reserva; desempate menor índice
    job.update(state="claimed", by=worker, tries=job["tries"] + 1)
    return "ok", index


def finish(state, index, ok):
    state["jobs"][str(index)]["state"] = "done" if ok else "failed"


def release(state, worker):
    """Cenários reservados por `worker` e não terminados voltam a ser dele (falhos, retomáveis)."""
    n = 0
    for job in state["jobs"].values():
        if job["state"] == "claimed" and job["by"] == worker:
            job["state"] = "failed"
            n += 1
    return n


def counts(state):
    out = {}
    for job in state["jobs"].values():
        out[job["state"]] = out.get(job["state"], 0) + 1
    return out


@contextmanager
def locked(path):
    """Abre o JSON da fila sob flock exclusivo e grava atomicamente ao sair."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = json.loads(path.read_text()) if path.exists() else {"jobs": {}}
        yield state
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        os.replace(tmp, path)


def completed_ids(roots):
    """Ids de cenário com 00, A0 e AD concluídos (só json: não precisa de torch)."""
    seen = {}
    for root in roots:
        for manifest in Path(root).glob("**/pronto/manifest.json"):
            if (manifest.parent / "steps.csv").exists():
                meta = json.loads(manifest.read_text(encoding="utf8"))
                seen.setdefault(meta["scenario"]["id"], set()).add(meta["variant"])
    return {sid for sid, v in seen.items() if set(VARIANTS) <= v}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("command", choices=("init", "extend", "reabrir", "restringir", "liberar", "status", "claim",
                                            "done", "fail", "release"))
    parser.add_argument("index", nargs="?", type=int)
    parser.add_argument("--dir", type=Path, default=Path("queue_v2"))
    parser.add_argument("--scenarios", type=Path)
    parser.add_argument("--first", type=int)
    parser.add_argument("--roots", type=Path, nargs="*", default=[])
    parser.add_argument("--worker")
    parser.add_argument("--ids", type=Path, help="restringir: arquivo do split (p.ex. configs/split_v3.json)")
    parser.add_argument("--chave", default="train", help="restringir: lista do split que continua na fila")
    parser.add_argument("--budget", type=int, default=0)
    parser.add_argument("--base", type=int, default=250)
    parser.add_argument("--per-host", type=float, default=21.0)
    parser.add_argument("--safety", type=int, default=200)
    parser.add_argument("--prefer", choices=("large", "small"), default="large",
                        help="large: maior job que cabe; small: menor que cabe (máquinas de pouca RAM)")
    parser.add_argument("--simplest", action="store_true",
                        help="com --first N, pega os N cenários de MENOR topologia (metade mais simples)")
    parser.add_argument("--tamanho", choices=("small", "large"), default=None,
                        help="claim: só cenários desse porte (strata.size; a fila precisa ter sido criada com ele)")
    args = parser.parse_args(argv)
    path = args.dir / "queue.json"
    with locked(path) as state:
        if args.command == "init":
            from coord_seg_sla.experiments.scenarios import bank
            todos = list(bank(args.scenarios))
            custo = lambda s: s.get("ram_hosts", len(s["topology"]))
            if args.simplest:   # os N de MENOR topologia, preservando o índice original (sharding)
                indices = sorted(range(len(todos)), key=lambda i: custo(todos[i]))[: args.first]
            else:
                indices = list(range(len(todos)))[: args.first]
            ready = completed_ids(args.roots)
            costs = {i: custo(todos[i]) for i in sorted(indices)}
            sizes = {i: (todos[i].get("strata") or {}).get("size") for i in costs}
            done = {i for i in costs if todos[i]["id"] in ready}
            state.clear()
            state.update(init_state(costs, done, sizes))
            print(f"fila criada: {len(costs)} cenários, {len(done)} já concluídos")
        elif args.command == "extend":
            # acrescenta cenários novos (índices ainda fora da fila) sem tocar nos existentes
            from coord_seg_sla.experiments.scenarios import bank
            if not state.get("jobs"):
                parser.error("fila vazia: rode 'init' antes de 'extend'")
            scenarios = list(bank(args.scenarios))[: args.first]
            ready = completed_ids(args.roots)
            novos = {i: s.get("ram_hosts", len(s["topology"])) for i, s in enumerate(scenarios)
                     if str(i) not in state["jobs"]}
            done = {i for i, s in enumerate(scenarios) if i in novos and s["id"] in ready}
            state["jobs"].update(init_state(novos, done)["jobs"])
            print(f"fila ampliada: +{len(novos)} cenários (total {len(state['jobs'])}), {len(done)} já concluídos")
        elif args.command == "reabrir":
            # cenários concluídos voltam para a MESMA máquina que os fez (estado 'failed' com tentativas
            # zeradas: só o próprio worker o pega), p.ex. para rodar mais uma repetição do AD — o
            # run_simulation pula os runs que já existem naquela máquina
            n = 0
            for j in state["jobs"].values():
                if j["state"] == "done" and j["by"]:
                    j.update(state="failed", tries=0)
                    n += 1
            print(f"reabertos {n} cenários (cada um volta para a máquina que o fez)")
        elif args.command == "restringir":
            # só os cenários da lista `--chave` do split continuam na fila; os outros ainda não feitos
            # (pendentes ou falhos) ficam 'fora' — ninguém os pega. Os em andamento terminam normalmente.
            import json as _json
            from coord_seg_sla.experiments.scenarios import bank
            manter = set(_json.loads(args.ids.read_text())[args.chave])
            todos = list(bank(args.scenarios))
            n_fora = n_fica = 0
            for i, j in state["jobs"].items():
                if todos[int(i)]["id"] in manter:
                    n_fica += j["state"] in ("pending", "failed")
                elif j["state"] in ("pending", "failed"):
                    j["state"] = "fora"
                    n_fora += 1
            print(f"fila restrita a '{args.chave}': {n_fora} cenários fora; {n_fica} de '{args.chave}' ainda a fazer")
        elif args.command == "liberar":
            n = 0
            for j in state["jobs"].values():
                if j["state"] == "fora":
                    j.update(state="pending", tries=0)
                    n += 1
            print(f"liberados {n} cenários (voltaram para a fila)")
        elif args.command == "claim":
            result, index = claim(state, args.worker, args.budget, args.base, args.per_host,
                                   args.safety, args.prefer, args.tamanho)
            print(f"{result} {index}" if result == "ok" else result)
        elif args.command in ("done", "fail"):
            finish(state, args.index, args.command == "done")
            print("ok")
        elif args.command == "release":
            print(f"liberados {release(state, args.worker)}")
        else:
            by = {}
            for j in state["jobs"].values():
                if j["by"]:
                    by.setdefault(j["by"], {}).setdefault(j["state"], 0)
                    by[j["by"]][j["state"]] += 1
            print(json.dumps(dict(total=counts(state), por_maquina=by), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.exit(main())
