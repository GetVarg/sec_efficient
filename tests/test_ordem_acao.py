"""Ordem ação × espera do ritmo no passo do ambiente (sem Mininet)."""
from types import SimpleNamespace

import coord_seg_sla.net.smart_env_base as base
from coord_seg_sla.experiments.policies import IDLE


def _env(ordem, timing):
    env = base.SmartEnv.__new__(base.SmartEnv)
    env.timing = dict(capture_window_s=2.5, processing_budget_s=5.0, fixed_cadence=True, **timing)
    env.schedule, env.index = [("antes", 2.5)], 0
    env.fabric = SimpleNamespace(groups={}, stop_attack=lambda *a: ordem.append("para_ataque"),
                                 attacker_ips={}, attackers={}, bandwidth={}, paths={}, services={})
    env.valid_actions = lambda: []
    env.apply = lambda a: ordem.append("aplica") or 0.0
    env.measure = lambda d, label: (ordem.append("mede") or ("obs", {}, 0.1))
    env.reward = SimpleNamespace(evaluate=lambda *a: 0.0)
    env.attack_on, env.window_start, env.cadence_late_s = False, 0.0, 0.0
    env.scenario, env.seed, env.variant = {"id": "s"}, 1, "AD"
    env.instance = SimpleNamespace(worker_id=0)
    env.delivered = {}
    return env


def test_padrao_espera_antes_de_aplicar(monkeypatch):
    ordem = []
    monkeypatch.setattr(base, "esperar_cadencia", lambda *a: ordem.append("espera") or 0.0)
    _env(ordem, {}).step(IDLE)
    assert ordem == ["espera", "para_ataque", "aplica", "mede"]


def test_imediata_aplica_antes_de_esperar(monkeypatch):
    ordem = []
    monkeypatch.setattr(base, "esperar_cadencia", lambda *a: ordem.append("espera") or 0.0)
    *_, rec = _env(ordem, {"action_timing": "immediate"}).step(IDLE)
    assert ordem == ["aplica", "espera", "para_ataque", "mede"]
    assert rec.resources["action_lead_s"] >= 0.0
