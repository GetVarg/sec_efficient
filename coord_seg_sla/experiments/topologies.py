"""Gerador determinístico de topologias genéricas de hosts.

Reaproveita o esquema de endereçamento do gerador do SMART
(``tools/hoststopo/HostsTopoGenerator.py`` @756d92f): ``ip = 10.0.1.{k}``,
``mac = 00:00:00:00:00:{k:02d}``, ``router_switch = s{k}`` (ignorado pelo
``fabric``) e ``default_path_switch = s{101+i}`` (define o grupo). Ver
``docs/ORIGENS.md``.

A aleatoriedade é uma camada por cima do esquema do SMART: sorteia o número
de grupos e a população (assimétrica) de cada grupo, com o total limitado a
99 hosts -- limite do octeto final do IP e do MAC de dois dígitos do SMART.
As topologias são genéricas (grupos de hosts de tamanhos variados), fiéis à
avaliação do SMART, que generaliza entre tamanhos e pontos de entrada.
"""

import argparse
import json
from pathlib import Path
from random import Random

from coord_seg_sla import ROOT
from coord_seg_sla.core.seeding import derive_seed

IP_BASE = "10.0.1"            # Origem: SMART HostsTopoGenerator (IP_BASE)
MAC_BASE = "00:00:00:00:00"   # Origem: SMART HostsTopoGenerator (MAC_BASE)
HOST_LIMIT = 75               # teto de hosts por topologia (o escalonador empacota
                              #   por tamanho; o esquema do SMART suporta até 99)
GROUPS_RANGE = (2, 8)         # nº de grupos (switches controlados s101..s108)
HOSTS_RANGE = (1, 30)         # hosts por grupo


def _host(number, group):
    """Monta um host no formato SMART a partir do seu número global."""
    return {
        "ip": f"{IP_BASE}.{number}",
        "router_switch": f"s{number}",
        "mac": f"{MAC_BASE}:{number:02d}",
        "default_path_switch": group,
    }


def sample_shape(rng, groups_range=GROUPS_RANGE, hosts_range=HOSTS_RANGE, limit=HOST_LIMIT):
    """Sorteia o formato ``(n_1, ..., n_G)`` da topologia.

    ``G`` vem de ``groups_range``; cada ``n_i`` de ``hosts_range``. O
    preenchimento é grupo a grupo com um orçamento corrente que reserva o
    mínimo para os grupos restantes, garantindo total <= ``limit`` sem
    rejeição e preservando a assimetria entre grupos.
    """
    lo, hi = hosts_range
    groups = rng.randint(*groups_range)
    if groups * lo > limit:
        raise ValueError("Faixa de grupos incompatível com o limite de hosts")
    shape = []
    for index in range(groups):
        remaining = groups - index - 1
        ceiling = min(hi, limit - sum(shape) - remaining * lo)
        shape.append(rng.randint(lo, ceiling))
    return shape


def build(shape):
    """Compila um formato ``(n_1, ..., n_G)`` no JSON de topologia do SMART."""
    hosts, number = {}, 1
    for index, count in enumerate(shape):
        group = f"s{101 + index}"
        for _ in range(count):
            hosts[f"h{number}"] = _host(number, group)
            number += 1
    return hosts


def generate(seed, **kwargs):
    """Topologia determinística a partir de uma seed inteira."""
    return build(sample_shape(Random(derive_seed("topology", seed)), **kwargs))


def _filename(index, shape):
    return f"gen-{index:04d}-g{len(shape)}-h{sum(shape)}.json"


def write_bank(out_dir, count, master_seed=0, **kwargs):
    """Gera ``count`` topologias distintas por formato em ``out_dir``.

    Formatos repetidos (mesmo vetor ordenado de hosts por grupo) são
    descartados, de modo que não há dois arquivos idênticos.
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    seen, names, attempt = set(), [], 0
    while len(names) < count:
        shape = tuple(sample_shape(Random(derive_seed("bank", master_seed, attempt)), **kwargs))
        attempt += 1
        if shape in seen:
            continue
        seen.add(shape)
        name = _filename(len(names), shape)
        (out / name).write_text(json.dumps(build(list(shape)), indent=2) + "\n", encoding="utf8")
        names.append(name)
    return names


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Gerador de topologias genéricas de hosts")
    parser.add_argument("--count", type=int, default=16, help="quantas topologias gerar")
    parser.add_argument("--seed", type=int, default=0, help="seed mestre do banco")
    parser.add_argument("--out", default=str(ROOT / "configs/smart_topologies"))
    parser.add_argument("--g-min", type=int, default=GROUPS_RANGE[0])
    parser.add_argument("--g-max", type=int, default=GROUPS_RANGE[1])
    parser.add_argument("--h-min", type=int, default=HOSTS_RANGE[0])
    parser.add_argument("--h-max", type=int, default=HOSTS_RANGE[1])
    args = parser.parse_args()
    generated = write_bank(
        args.out,
        args.count,
        args.seed,
        groups_range=(args.g_min, args.g_max),
        hosts_range=(args.h_min, args.h_max),
    )
    for name in generated:
        print(name)
