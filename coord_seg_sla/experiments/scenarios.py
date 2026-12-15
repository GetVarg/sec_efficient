import hashlib
import json
import math
import random
import yaml
from coord_seg_sla import ROOT
from coord_seg_sla.core.seeding import RANGES, derive_seed
from coord_seg_sla.core.sla import load_classes


def load_baselines(path=ROOT / "configs/topology_baselines.json"):
    """Linha de base (latência/jitter/perda limpa) por topologia, medida por calibrate_sla."""
    if not path.exists():
        raise FileNotFoundError(
            f"{path} não existe. Rode primeiro:\n"
            "  sudo .venv/bin/python -m scripts.calibrate_sla\n"
            "para medir a linha de base de cada topologia (o limiar de SLA é relativo a ela)."
        )
    return json.loads(path.read_text())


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
    baselines = load_baselines()
    factor_ranges = load_classes()
    for index in range(config["count"]):
        seed = lo + index
        rng = random.Random(derive_seed(seed, "scenario"))
        topology = rng.choice(config["topologies"])
        spec = json.loads((ROOT / "configs/smart_topologies" / topology).read_text())
        groups = sorted({h["default_path_switch"] for h in spec.values()})
        base = baselines.get(topology)
        if base is None:
            raise KeyError(
                f"topologia {topology} sem linha de base em topology_baselines.json; "
                "rode scripts.calibrate_sla."
            )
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
            classes={
                g: thresholds_for(
                    rng.choice(config["sla_classes"]), base, factor_ranges, rng
                )
                for g in groups
            },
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
