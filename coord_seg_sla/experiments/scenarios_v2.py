"""Banco de cenários do dataset v2 (schema 2).

Diferenças em relação ao v1 (`scenarios.bank`), que permanece intocado:
  * rede = grafo de switches de uma das famílias de `topologies_v2`;
  * carga legítima dimensionada por ρ_L e atacante com ponto de entrada e ι;
  * estratos balanceados por construção: família × faixa de carga em contagem
    exata (i mod 12), e ι, ponto de entrada e tipo de ataque balanceados por
    blocos embaralhados — qualquer prefixo do banco (p.ex. o piloto, os
    primeiros 120) já cobre todos os estratos de forma equilibrada;
  * limiares de SLA do `sla_config` do próprio banco (fator crítico ≥ 1,1).
O hospedeiro (`topology`) usa o mesmo formato do v1, então tudo que conta
hosts por grupo continua valendo.
"""

import hashlib
import json
from collections import Counter
from random import Random

import yaml

from coord_seg_sla import ROOT
from coord_seg_sla.core.seeding import RANGES, derive_seed
from .topologies import build, sample_shape
from .topologies_v2 import build_network, describe

SCHEMA = 2
SMALL_NETWORK = 45        # hosts; separa "pequena" de "grande" na avaliação por tamanho


def balanced(levels, index, label):
    """`levels` em ordem embaralhada por bloco: cada bloco de len(levels) cobre todos uma vez."""
    block, position = divmod(index, len(levels))
    order = list(levels)
    Random(derive_seed("quota", label, block)).shuffle(order)
    return order[position]


def ram_hosts(n_clients, n_groups, n_switches):
    """Hosts "equivalentes" para o escalonador de RAM: clientes + 2 por switch além dos 1+2G do v1."""
    return n_clients + 2 * max(0, n_switches - (1 + 2 * n_groups))


def bank_v2(config):
    from .scenarios import sample_phases

    lo, hi = RANGES[config["split"]]
    offset = config.get("seed_offset", 0)
    if not 1 <= config["count"] <= hi - lo + 1 - offset:
        raise ValueError("Número de cenários fora da faixa")
    classes = yaml.safe_load((ROOT / config["sla_config"]).read_text(encoding="utf8"))
    families, bands = config["families"], sorted(config["load_bands"])
    for index in range(config["count"]):
        seed = lo + offset + index
        rng = Random(derive_seed(seed, "scenario"))
        family = families[index % len(families)]
        band = bands[(index // len(families)) % len(bands)]
        iota = balanced(config["intensities"], index, "iota")
        entry_kind = balanced(config["entry_kinds"], index, "entry")
        attack_type = balanced(config["attack_types"], index, "attack")
        topology = build(sample_shape(Random(derive_seed("topology", seed)),
                                      **config.get("shape", {})))
        per_group = Counter(h["default_path_switch"] for h in topology.values())
        groups = sorted(per_group)
        rho = Random(derive_seed(seed, "rho")).uniform(*config["load_bands"][band])
        network = build_network(
            family, groups, dict(per_group), rho, entry_kind,
            config["link_capacities_mbps"], config["link_delays_ms"],
            Random(derive_seed(seed, "network")),
        )
        network["attacker"]["intensity"] = iota
        scenario = dict(
            schema=SCHEMA,
            seed=seed,
            topology=topology,
            network=network,
            phases=sample_phases(config["phase_plan"], Random(derive_seed(seed, "phases"))),
            reserve=config["reserve_per_service"],
            attack=dict(type=attack_type, profile=rng.choice(config["attack_profiles"])),
            class_names={g: rng.choice(config["sla_classes"]) for g in groups},
            factor_ranges={cls: classes[cls] for cls in config["sla_classes"]},
        )
        summary = describe(network)
        scenario["strata"] = dict(
            summary, band=band, rho=round(rho, 3), iota=iota, attack_type=attack_type,
            profile=scenario["attack"]["profile"], n_groups=len(groups), n_hosts=len(topology),
            size="small" if len(topology) <= SMALL_NETWORK else "large",
        )
        scenario["ram_hosts"] = ram_hosts(len(topology), len(groups), summary["n_switches"])
        scenario["id"] = hashlib.sha256(
            json.dumps(scenario, sort_keys=True).encode()
        ).hexdigest()[:16]
        yield scenario
