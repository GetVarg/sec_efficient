"""Recompensa offline recalculada a partir de steps.csv e do manifesto.

Função pura, compartilhada pelo pré-processamento e pela avaliação. Não usa o
SmartReward do ambiente e não contém nenhum termo de segurança: mede dano de SLA
e custo operacional. O retorno padrão é relativo ao A0 do mesmo cenário.

Alinhamento: a linha i do steps.csv traz a ação i e a observação resultante dela.
A recompensa da decisão i (i >= 1) usa a observação i (após a ação) e a i-1 (antes);
a decisão 0 não tem observação anterior gravada e nunca é alvo de treino.
"""

import csv
import json
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

csv.field_size_limit(10 ** 9)  # as linhas podem trazer JSON grande (amostras do ground truth)

METRICS = ("latency_s", "jitter_s", "loss")
SEVERE_LATENCY_S = 2.0  # latência sem transações conta como violação severa
EPSILON = 1e-8          # só protege o denominador de um limite igual a zero


@dataclass(frozen=True)
class RewardConfig:
    """Pesos provisórios; λ_op e o bônus de rollback saem da análise de sensibilidade."""

    w_mag: float = 0.4
    w_dur: float = 0.5
    w_trend: float = 0.1
    lam_op: float = 0.15
    w_rep: float = 0.5          # peso de C_rep dentro de C_op
    w_act: float = 0.5          # peso de C_act dentro de C_op
    top_fraction: float = 0.3   # fração dos grupos mais degradados em C_mag
    tolerance: float = 0.0      # ε de C_dur (ε = 0 fechado: tolerância não ajudou)
    rollback_bonus: float = 0.05
    # C_dur suave: 0 = como sempre foi (grupo "violado ou não", u > ε); τ > 0 = cada grupo conta
    # min(1, u/τ) — quem mal passou do limite conta pouco, quem passou muito conta inteiro (sem salto)
    dur_soft: float = 0.0

    def __post_init__(self):
        cap = self.lam_op * self.w_act
        if not 0 <= self.rollback_bonus <= cap + 1e-12:
            raise ValueError(f"O bônus de rollback deve ficar em [0, {cap}] (custo máximo de uma intervenção)")
        if not 0 < self.top_fraction <= 1 or self.tolerance < 0 or self.dur_soft < 0:
            raise ValueError("Parâmetros de agregação inválidos")


def load_run(folder):
    """Devolve (manifest, linhas decodificadas) de uma pasta `pronto/`."""
    folder = Path(folder)
    meta = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    rows = []
    with (folder / "steps.csv").open(encoding="utf8", newline="") as stream:
        for i, row in enumerate(csv.DictReader(stream)):
            if int(row["step"]) != i:
                raise ValueError("Trajetória descontínua")
            rows.append({"action": json.loads(row["action"]),
                         "observation": json.loads(row["observation"]),
                         "resources": json.loads(row["resources"])})
    return meta, rows


def group_damage(margins, limits):
    """U_g de um grupo: 0,5·max_k u + 0,5·média_k u, com u = v/(1+v), v = max(0, (x-L)/L).

    `margins` = (latência, jitter, perda) como L - x; None significa medição ausente.
    Latência ausente vale 2,0 s (violação severa); jitter e perda ausentes não violam.
    """
    u = []
    for metric, margin, limit in zip(METRICS, margins, limits):
        if margin is None or (isinstance(margin, float) and math.isnan(margin)):
            value = SEVERE_LATENCY_S if metric == "latency_s" else 0.0
            excess = value - limit
        else:
            excess = -margin
        v = max(0.0, excess / max(limit, EPSILON))
        u.append(v / (1.0 + v))
    return 0.5 * max(u) + 0.5 * sum(u) / len(u)


def window_terms(scenario, observation, resources, config=RewardConfig()):
    """C_mag, C_dur e C_rep de uma observação (após uma ação)."""
    names = sorted(scenario["classes"])
    hosts = Counter(h["default_path_switch"] for h in scenario["topology"].values())
    damage = []
    for i, name in enumerate(names):
        cls = scenario["classes"][name]
        limits = [cls["tolerable_" + m] for m in METRICS]
        damage.append(group_damage(observation["sla"][i][1:4], limits))
    k = math.ceil(config.top_fraction * len(names))
    worst = sorted(range(len(names)), key=lambda g: -damage[g])[:k]
    weight = sum(hosts[names[g]] for g in worst)
    c_mag = sum(hosts[names[g]] * damage[g] for g in worst) / weight if weight else 0.0
    if config.dur_soft > 0:
        c_dur = sum(min(1.0, u / config.dur_soft) for u in damage) / len(names)
    else:
        c_dur = sum(u > config.tolerance for u in damage) / len(names)
    pool = 1 + scenario["reserve"]
    c_rep = (sum(max(0, resources["replicas"][n] - 1) / (pool - 1) for n in names) / len(names)
             if pool > 1 else 0.0)
    return c_mag, c_dur, c_rep


def episode_rewards(scenario, rows, config=RewardConfig()):
    """Recompensa de cada decisão alvo (linhas 1..N-1), com seus componentes.

    Retorna dict de listas de tamanho N-1 alinhadas às ações alvo rows[1:].
    """
    if len(rows) < 2:
        raise ValueError("São necessárias duas linhas para ter uma decisão alvo")
    terms = [window_terms(scenario, r["observation"], r["resources"], config) for r in rows]
    out = {key: [] for key in ("reward", "sla", "op", "trend", "c_mag", "c_dur", "c_rep", "c_act", "bonus")}
    for i in range(1, len(rows)):
        mag, dur, rep = terms[i]
        trend = terms[i - 1][0] - mag
        kind = rows[i]["action"]["action_type"].partition(":")[0]
        act = float(kind not in ("NOTHING", "rollback"))
        sla = -config.w_mag * mag - config.w_dur * dur + config.w_trend * trend
        op = config.w_rep * rep + config.w_act * act
        # Bônus só se a transição anterior piorou a magnitude (C_trend(t-1) < 0).
        worsened = i >= 2 and terms[i - 2][0] - terms[i - 1][0] < 0
        bonus = config.rollback_bonus if kind == "rollback" and worsened else 0.0
        out["reward"].append(sla - config.lam_op * op + bonus)
        for key, value in (("sla", sla), ("op", op), ("trend", trend), ("c_mag", mag),
                           ("c_dur", dur), ("c_rep", rep), ("c_act", act), ("bonus", bonus)):
            out[key].append(value)
    return out


def relative_rewards(ad, a0):
    """r_AD - r_A0 por decisão, com a mesma fórmula; exige o mesmo número de janelas."""
    if len(ad["reward"]) != len(a0["reward"]):
        raise ValueError("AD e A0 do mesmo cenário devem ter o mesmo número de janelas")
    return [a - b for a, b in zip(ad["reward"], a0["reward"])]


def returns_to_go(rewards):
    """R̂_t = soma de r_j para j >= t."""
    total, out = 0.0, []
    for r in reversed(rewards):
        total += r
        out.append(total)
    return out[::-1]


def containment(ad, a0):
    """ρ = 1 - ΣH_AD/ΣH_A0, com H = dano de SLA (magnitude + duração) por janela.

    Retorna None quando o A0 não tem dano. Só mede o que o A0 já sofreria.
    """
    def harm(t):
        return sum(m + d for m, d in zip(t["c_mag"], t["c_dur"]))

    base = harm(a0)
    return None if base <= 0 else 1.0 - harm(ad) / base
