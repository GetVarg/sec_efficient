import hashlib
import json
import math
import random
import yaml
from coord_seg_sla import ROOT
from coord_seg_sla.core.seeding import RANGES, derive_seed


def bank(path=ROOT / "configs/scenarios.yaml"):
    config = yaml.safe_load(path.read_text())
    lo, hi = RANGES[config["split"]]
    if not 1 <= config["count"] <= hi - lo + 1:
        raise ValueError("Número de cenários fora da faixa")
    for index in range(config["count"]):
        seed = lo + index
        rng = random.Random(derive_seed(seed, "scenario"))
        topology = rng.choice(config["topologies"])
        spec = json.loads((ROOT / "configs/smart_topologies" / topology).read_text())
        groups = sorted({h["default_path_switch"] for h in spec.values()})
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
            classes={g: rng.choice(config["sla_classes"]) for g in groups},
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
