"""Representação offline de grupos e enlaces, sem rótulos do experimento."""

from collections import Counter
from dataclasses import dataclass
import math

import torch


CLASSES = ("critico", "padrao", "melhor_esforco")
METRICS = ("latency_s", "jitter_s", "loss")
STATS = ("mean", "p50", "p95", "p99", "n")
GROUP_FIELDS = (
    ["hosts"]
    + [f"{metric}_{stat}" for metric in ("latency_s", "jitter_s", "throughput_bps")
       for stat in ("min", "max", "mean", "std")]
    + [f"{metric}_transaction_{stat}" for metric in METRICS[:2] for stat in STATS]
    + ["loss", *CLASSES]
    + [f"{prefix}_{metric}" for prefix in ("limit", "margin", "relative") for metric in METRICS]
    + ["alert", "alert_fraction", "utilization", "active", "available", "headroom"]
)
LINK_FIELDS = ["bandwidth_bps", "max_bps", "throughput_bps", "utilization",
               "residual_bps", "groups", "hosts"]
BOUNDED = {"loss", *CLASSES, "limit_loss", "alert", "alert_fraction", "headroom"}


@dataclass
class Frame:
    groups: torch.Tensor
    links: torch.Tensor
    active_edges: torch.Tensor


def _tensor(rows):
    return torch.tensor([[math.nan if x is None else x for x in row] for row in rows],
                        dtype=torch.float32)


def _frame_v2(scenario, obs, resources, epsilon):
    """Extração v2: grafo bipartido grupos x enlaces em topologia geral multi-enlace.

    Grupos: os mesmos 42 campos do v1. Enlaces: 7 campos recalculados da incidência
    das rotas ativas (a linha kpi do enlace no dado v2 é placeholder). Arestas =
    máscara da rota ativa; as alternativas são o complemento (bipartido completo),
    como o GraphLayer espera.
    """
    names = sorted(scenario["classes"])
    n_groups = obs["entity_type"].count("HOST_GROUP")
    n_links = obs["entity_type"].count("LINK")
    expected = ["HOST_GROUP"] * n_groups + ["LINK"] * n_links
    if obs["entity_type"] != expected or not all(obs["mask"]):
        raise ValueError("Esperadas entidades reais na ordem do coletor (grupos, depois enlaces)")
    if n_groups != len(names):
        raise ValueError("Número de grupos difere do número de classes")
    link_list = scenario["network"]["links"]
    if n_links != len(link_list):
        raise ValueError("Número de enlaces na observação difere da topologia")
    pair_to_link = {}
    for idx, link in enumerate(link_list):
        pair_to_link[(link["a"], link["b"])] = idx
        pair_to_link[(link["b"], link["a"])] = idx
    group_routes = scenario["network"]["groups"]
    counts = Counter(host["default_path_switch"] for host in scenario["topology"].values())
    edges = torch.zeros(n_groups, n_links, dtype=torch.bool)
    groups, rates = [], []
    for i, name in enumerate(names):
        kpi = obs["kpi"][i]
        threshold = scenario["classes"][name]
        limits = [threshold["tolerable_" + metric] for metric in METRICS]
        margins = obs["sla"][i][1:4]
        relative = [m / (limit or epsilon) for m, limit in zip(margins, limits)]
        stats = obs.get("sla_percentiles", {}).get(name, {})
        percentiles = [stats.get(metric, {}).get(stat) for metric in METRICS[:2] for stat in STATS]
        active = resources["replicas"][name]
        pool = 1 + scenario["reserve"]
        groups.append([counts[name], *kpi[:12], *percentiles, kpi[27],
                       *(threshold["sla_class"] == cls for cls in CLASSES),
                       *limits, *margins, *relative, obs["attack_detected"][i], kpi[14],
                       kpi[12], active, pool - active, (pool - active) / pool])
        rates.append(counts[name] * kpi[10])
        route = group_routes[name]["paths"][resources["paths"][name]]
        for a, b in zip(route, route[1:]):
            edges[i, pair_to_link[(a, b)]] = True
    links = []
    for j in range(n_links):
        clients = edges[:, j].nonzero().flatten().tolist()
        rate = sum(rates[g] for g in clients)
        capacity = resources["bandwidth_mbps"][link_list[j]["name"]] * 1e6
        links.append([capacity, 10e6, rate, (rate / capacity) if capacity else 0.0,
                      max(0.0, capacity - rate), len(clients),
                      sum(counts[names[g]] for g in clients)])
    return Frame(_tensor(groups), _tensor(links), edges)


def frame_from_record(scenario, row, epsilon=1e-8):
    """Recebe uma linha decodificada e o cenário do manifesto da mesma run.

    A vazão do enlace estima apenas o tráfego dos clientes e exclui o volume
    do ataque. Seus efeitos aparecem pelos alertas e pela degradação observada.
    """
    if epsilon <= 0 or not math.isfinite(epsilon):
        raise ValueError("Referência de margem inválida")
    obs, resources = row["observation"], row["resources"]
    if scenario.get("schema", 1) != 1:
        return _frame_v2(scenario, obs, resources, epsilon)
    names = sorted(scenario["classes"])
    expected_types = ["HOST_GROUP"] * len(names) + ["LINK"] * len(names)
    if obs["entity_type"] != expected_types or not all(obs["mask"]):
        raise ValueError("Esperadas entidades reais na ordem do coletor")
    counts = Counter(host["default_path_switch"] for host in scenario["topology"].values())
    link_index = {name: i for i, name in enumerate(names)}
    edges = torch.zeros(len(names), len(names), dtype=torch.bool)
    groups, rates = [], []
    for i, name in enumerate(names):
        kpi = obs["kpi"][i]
        threshold = scenario["classes"][name]
        limits = [threshold["tolerable_" + metric] for metric in METRICS]
        margins = obs["sla"][i][1:4]
        relative = [m / (limit or epsilon) for m, limit in zip(margins, limits)]
        stats = obs.get("sla_percentiles", {}).get(name, {})
        percentiles = [stats.get(metric, {}).get(stat) for metric in METRICS[:2] for stat in STATS]
        active = resources["replicas"][name]
        pool = 1 + scenario["reserve"]
        groups.append([counts[name], *kpi[:12], *percentiles, kpi[27],
                       *(threshold["sla_class"] == cls for cls in CLASSES),
                       *limits, *margins, *relative, obs["attack_detected"][i], kpi[14],
                       kpi[12], active, pool - active, (pool - active) / pool])
        edges[i, link_index[resources["paths"][name]]] = True
        rates.append(counts[name] * kpi[10])
    links = []
    for i, name in enumerate(names):
        clients = edges[:, i].nonzero().flatten().tolist()
        rate = sum(rates[g] for g in clients)
        capacity = resources["bandwidth_mbps"][name] * 1e6
        links.append([capacity, 10e6, rate, rate / capacity, max(0., capacity - rate),
                      len(clients), sum(counts[names[g]] for g in clients)])
    return Frame(_tensor(groups), _tensor(links), edges)


class FeatureScale(torch.nn.Module):
    """Ajustar exclusivamente com linhas de treino. NaN representa ausência."""

    def __init__(self, fields):
        super().__init__()
        self.fields = tuple(fields)
        self.register_buffer("fitted", torch.tensor(False))
        self.register_buffer("center", torch.zeros(len(fields)))
        self.register_buffer("scale", torch.ones(len(fields)))

        self.register_buffer("log_scale", torch.ones(len(fields)))
        self.register_buffer("heavy", torch.tensor([
            field.startswith(("margin_", "relative_", "throughput_bps"))
            or (field.startswith(("latency_s_", "jitter_s_")) and not field.endswith("_n"))
            for field in fields
        ], dtype=torch.bool))

    def _compress(self, values):
        compressed = values.sign() * torch.log1p(values.abs() / self.log_scale)
        return torch.where(self.heavy, compressed, values)

    @torch.no_grad()
    def fit(self, training_rows):
        if training_rows.ndim != 2 or not len(training_rows) or torch.isinf(training_rows).any():
            raise ValueError("Amostras de treino inválidas")
        if training_rows.shape[1] != len(self.fields):
            raise ValueError("Número de atributos incompatível")
        # A ordem canônica torna as reduções por coluna reproduzíveis.
        training_rows = training_rows.to(self.center).sort(dim=0).values
        median = torch.nanquantile(training_rows.abs(), 0.5, dim=0)
        self.log_scale.copy_(torch.where(self.heavy, median.nan_to_num().clamp_min(1e-8), 1.))
        training_rows = self._compress(training_rows)
        valid = ~training_rows.isnan()
        n = valid.sum(0).clamp(min=1)
        mean = training_rows.nan_to_num().sum(0) / n
        std = ((training_rows - mean).nan_to_num().square().sum(0) / n).sqrt()
        continuous = mean.new_tensor([f not in BOUNDED for f in self.fields], dtype=torch.bool)
        self.center.copy_(torch.where(continuous, mean, 0.))
        self.scale.copy_(torch.where(continuous & (std > 0), std, 1.))

        self.fitted.fill_(True)

    def forward(self, values):
        if not self.fitted:
            raise RuntimeError("É preciso ajustar a escala apenas com linhas de treino")
        missing = values.isnan()
        normalized = ((self._compress(values) - self.center) / self.scale).masked_fill(missing, 0.)
        return torch.cat((normalized, missing.to(values.dtype)), dim=-1)
