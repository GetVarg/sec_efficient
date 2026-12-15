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


def bank(path=ROOT / "configs/scenarios.yaml"):
    config = yaml.safe_load(path.read_text())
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
        scenario = dict(
            seed=seed,
            topology=topology,
            phases=config["phase_seconds"],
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
