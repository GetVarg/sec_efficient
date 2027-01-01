import hashlib
import json
import math
import random
import yaml
from coord_seg_sla import ROOT
from coord_seg_sla.core.seeding import RANGES, derive_seed
from coord_seg_sla.core.sla import load_classes
from .topologies import generate


def thresholds_for(cls, base, factor_ranges, rng):
    """Limiar de um serviço = base da topologia × fator sorteado na faixa da classe.

    Latência/jitter escalam com a base (SLA relativa ao tamanho da rede); a perda
    usa piso absoluto da classe (a base de perda é ~0).
    """
    r = factor_ranges[cls]
    factor = rng.uniform(r["factor_min"], r["factor_max"])
    return {
        "sla_class": cls,
        "tolerable_latency_s": round(base["latency_s"] * factor, 8),
        "tolerable_jitter_s": round(base["jitter_s"] * factor, 8),
        "tolerable_loss": r["tolerable_loss"],
    }


def sample_phases(plan, rng):
    window = plan["window_seconds"]
    total = plan["total_windows"]
    minimum = plan["min_windows"]

    if (
        not math.isfinite(window)
        or window <= 0
        or len(minimum) != 3
        or not isinstance(total, int)
        or any(not isinstance(n, int) or n < 1 for n in minimum)
        or sum(minimum) > total
    ):
        raise ValueError("Plano temporal inválido")

    candidates = []

    for first in range(minimum[0], total + 1):
        for second in range(minimum[1], total + 1):
            third = total - first - second

            if third >= minimum[2]:
                candidates.append((first, second, third))

    selected = rng.choice(candidates)

    return [n * window for n in selected]

def bank(path=ROOT / "configs/scenarios.yaml"):
    config = yaml.safe_load(path.read_text())
    if config.get("schema") == 2:   # dataset v2: gerador próprio; o v1 abaixo fica intocado
        from .scenarios_v2 import bank_v2

        yield from bank_v2(config)
        return
    lo, hi = RANGES[config["split"]]
    if not 1 <= config["count"] <= hi - lo + 1:
        raise ValueError("Número de cenários fora da faixa")
    seen = set()
    factor_ranges = load_classes()
    for index in range(config["count"]):
        seed = lo + index
        rng = random.Random(derive_seed(seed, "scenario"))
        topology = generate(seed)
        attempt = 0
        while (shape := tuple(h["default_path_switch"] for h in topology.values())) in seen:
            attempt += 1
            topology = generate(derive_seed(seed, "retry", attempt))
        seen.add(shape)
        groups = sorted(set(shape))
        if "attack_types" in config:
            attack = {
                "type": rng.choice(config["attack_types"]),
                "profile": rng.choice(config.get("attack_profiles", ["SV"])),
            }
        else:
            attack = config.get("attack")
        if "phase_plan" in config:
            phase_rng = random.Random(derive_seed(seed, "phases"))
            phases = sample_phases(config["phase_plan"], phase_rng)
        else:
            phases = config["phase_seconds"]
        scenario = dict(
            seed=seed,
            topology=topology,
            phases=phases,
            reserve=config["reserve_per_service"],
            attack=attack,
            class_names={g: rng.choice(config["sla_classes"]) for g in groups},
            factor_ranges={cls: factor_ranges[cls] for cls in config["sla_classes"]},
        )
        scenario["id"] = hashlib.sha256(
            json.dumps(scenario, sort_keys=True).encode()
        ).hexdigest()[:16]
        yield scenario


def windows(phases, seconds):
    if (
        len(phases) != 3
        or not math.isfinite(seconds)
        or seconds <= 0
        or any(not math.isfinite(t) or t < 0 for t in phases)
        or not sum(phases)
    ):
        raise ValueError("Durações inválidas")
    for name, remaining in zip(("antes", "durante", "depois"), phases):
        while remaining > 1e-9:
            length = min(remaining, seconds)
            yield name, length
            remaining -= length


def fases_em_janelas(plano, janela, rng_cenario, rng_realizacao):
    """Fases em JANELAS INTEIRAS (config de tempo `fases_em_janelas`; PLANO §12, C2).

    `plano` = {antes: [mín, máx], durante: [mín, máx], depois_min: n}. A duração do ataque (janelas de
    'durante') é do CENÁRIO — igual em todas as repetições; o início do ataque varia por REPETIÇÃO em
    janelas inteiras (antes sorteado em [mín, máx]); 'depois' completa o episódio, que tem sempre
    antes_máx + durante + depois_min janelas. Garante ≥ antes_mín janela(s) cheia(s) antes do ataque e
    ≥ depois_min depois, sem janelas fracionárias.
    """
    a_min, a_max = plano["antes"]
    d_min, d_max = plano["durante"]
    depois_min = plano["depois_min"]
    if not (1 <= a_min <= a_max and 1 <= d_min <= d_max and depois_min >= 1 and janela > 0):
        raise ValueError("Plano de fases em janelas inválido")
    durante = rng_cenario.randint(d_min, d_max)
    antes = rng_realizacao.randint(a_min, a_max)
    depois = a_max + depois_min - antes
    return [antes * janela, durante * janela, depois * janela]


def jitter_phases(phases, seconds, rng):
    """Varia o INÍCIO do ataque entre repetições, sem mudar a duração nem a potência.

    Desloca uma folga δ entre 'antes' e 'depois' (mantém 'durante' e a soma totais
    constantes), então o ataque começa um pouco antes/depois a cada repetição. δ fica
    limitado a uma janela de captura e nunca deixa 'antes'/'depois' negativos. É
    determinístico dado `rng` — a rede e a potência do ataque não mudam.
    """
    antes, durante, depois = phases
    span = min(seconds, antes, depois)
    if span <= 0:
        return [antes, durante, depois]
    delta = rng.uniform(-span, span)
    return [antes + delta, durante, depois - delta]
