"""Fixtures compartilhadas dos testes."""

import json

import pytest
import yaml

from coord_seg_sla import ROOT


@pytest.fixture(scope="session", autouse=True)
def topology_baselines():
    """Gera um topology_baselines.json placeholder para os testes rodarem bank()
    sem Mininet. Não sobrescreve um baseline real já existente; remove só o que criar."""
    path = ROOT / "configs/topology_baselines.json"
    if path.exists():
        yield
        return
    topos = set()
    for cfg in (ROOT / "configs").glob("scenarios*.yaml"):
        topos.update(yaml.safe_load(cfg.read_text()).get("topologies", []))
    path.write_text(json.dumps(
        {t: {"latency_s": 0.0015, "jitter_s": 0.0005, "loss": 0.0} for t in topos},
        indent=2,
    ))
    try:
        yield
    finally:
        path.unlink()
