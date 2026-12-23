"""Observação do dataset v2: linhas de grupos (iguais às do v1) + uma linha por enlace.

Os grupos reaproveitam `observe` do v1 passando a capacidade do gargalo do caminho
atual como "largura de banda" (a utilização do grupo fica throughput / gargalo).
As linhas de enlace trocam `bandwidth/10` por `capacidade/LINK_SCALE` e a
utilização medida nos contadores do OVS; os 27 valores restantes ficam em 0,
como no v1. Ordem das entidades: grupos (ordenados) e depois enlaces (ordenados
pelo nome ``a-b``).
"""

from .observation_base import observe
from .types import EntityType, Observation

LINK_SCALE = 20.0       # = maior capacidade possível de enlace (configs/scenarios_v2.yaml)


def link_row(capacity, utilization):
    return [capacity / LINK_SCALE, min(utilization, 2.0)] + [0.0] * 27


def observe_v2(groups, samples, flags, assignments, capacity_of, group_links, link_names,
               bandwidth, link_util, capacity=None):
    """`group_links[g]`: nomes dos enlaces do caminho atual; `capacity_of[g]`: gargalo (Mbit/s)."""
    base = observe(
        groups, samples, flags, assignments,
        bandwidth=capacity_of, paths={g: g for g in groups}, capacity=capacity,
    )
    count = len(groups)
    names = sorted(groups)
    rows = list(base.kpi[:count])
    limits = list(base.sla[:count])
    alerts = list(base.attack_detected[:count])
    for link in link_names:
        rows.append(link_row(bandwidth[link], link_util.get(link, 0.0)))
        limits.append([0, 0, 0, 0])
        alerts.append(int(any(alerts[i] for i, g in enumerate(names) if link in group_links[g])))
    total = count + len(link_names)
    return Observation(
        rows, limits, alerts,
        [EntityType.HOST_GROUP] * count + [EntityType.LINK] * len(link_names),
        [1] * total, [], sla_percentiles=base.sla_percentiles,
    )
