"""Oráculo reativo e análise do experimento do melhor caso, sem rede."""
import csv
import json
from types import SimpleNamespace

from coord_seg_sla.core.types import Action
from coord_seg_sla.experiments.oraculo import OraculoReativo
from coord_seg_sla.experiments.policies import IDLE
from scripts.melhor_caso import analisar, carregar
from tests.test_recalcular_sla import ATAQUE, LIMPO, _run


def _env():
    net = SimpleNamespace(groups={"a": [], "b": []}, link_names=["l1", "l2"],
                          path_links=lambda g: ["l1", "l2"], link_util={"l1": 0.2, "l2": 0.9})
    return SimpleNamespace(fabric=net, schedule=[("antes", 1), ("durante", 1), ("durante", 1), ("depois", 1)],
                           index=0, victims=set())


def test_oraculo_espera_o_ataque_e_age_uma_vez_na_vitima():
    env = _env()
    o = OraculoReativo("replica_increase")
    o.ligar(env)
    ops = [IDLE, Action(0, "replica_increase"), Action(1, "replica_increase")]
    assert o.choose(None, None, ops) == IDLE          # próxima janela: antes
    env.index = 1
    assert o.choose(None, None, ops) == IDLE          # a próxima é 'durante', mas ainda não viu o ataque
    env.index, env.victims = 2, {"b"}
    assert o.choose(None, None, ops) == Action(1, "replica_increase")
    assert o.choose(None, None, ops) == IDLE          # já tratou a vítima
    env.index = 3
    assert o.choose(None, None, ops) == IDLE          # ataque acabou


def test_oraculo_bw_no_enlace_mais_usado():
    env = _env()
    env.index, env.victims = 2, {"a"}
    o = OraculoReativo("bw_decrease")
    o.ligar(env)
    assert o.choose(None, None, [IDLE, Action(2, "bw_decrease"), Action(3, "bw_decrease")]) == Action(3, "bw_decrease")


def test_analisar_pareia_com_o_a0(tmp_path):
    a = tmp_path / "runs_mc" / "w0"
    _run(a, "s1", "00", "nothing", LIMPO)
    _run(a, "s1", "A0", "nothing", ATAQUE)
    _run(a, "s1", "AD", "forte_ph", LIMPO, acao="port_hopping")
    _run(a, "s1", "AD", "atual_ph", ATAQUE)
    dados = carregar([a.parent])
    texto = analisar(dados)
    linhas = {l.split()[0]: l for l in texto.splitlines() if l.startswith("  port_hopping")}
    assert "agiu em 1/1" in texto and "vence 1/1" in texto
    assert "forte − atual" in texto
