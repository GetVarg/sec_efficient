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


def test_escolher_total_e_min_durante(tmp_path, monkeypatch):
    import argparse
    import scripts.custo_ataque as ca
    import coord_seg_sla.experiments.scenarios as sc
    from scripts import melhor_caso
    cen = [dict(id=f"s{i}", phases=[2.5, 2.5 * (1 + i % 3), 5.0], topology=["h"] * (1 + i),
                strata=dict(attack_type="AB"[i % 2])) for i in range(30)]
    monkeypatch.setattr(sc, "bank", lambda path: cen)
    monkeypatch.setattr(ca, "custos", lambda roots, manter: [dict(sid=c["id"], custo=1.0, strata=c["strata"]) for c in cen])
    split = tmp_path / "split.json"
    split.write_text(json.dumps({"train": [c["id"] for c in cen]}))
    saida = tmp_path / "ids.json"
    melhor_caso.cmd_escolher(argparse.Namespace(roots=[], split=str(split), scenarios="x", min_durante=2,
                                                total=10, saida=str(saida)))
    d = json.loads(saida.read_text())
    ids = sum((d[m] for m in ("book", "pc4", "mint35")), [])
    assert len(ids) == 10 and sum(d["por_ataque"].values()) == 10
    assert all(int(i[1:]) % 3 != 0 for i in ids)            # i % 3 == 0 → 1 janela de ataque: fora


def test_oraculo_combinado_usa_a_acao_do_tipo_de_ataque():
    def run(sla, ataque="TCP", agiu=True):
        return dict(sla=sla, agiu=agiu, ataque=ataque, n_durante=3)
    dados = {}
    for k in range(6):
        atk = "UDP" if k % 2 else "TCP"
        dados[f"s{k}"] = {"A0": run(0.0, atk, False), "00": run(1.0, atk, False),
                          "v4_ph": run(1.0 if atk == "TCP" else -1.0, atk),   # ph só serve no TCP
                          "v4_fo": run(1.0 if atk == "UDP" else -1.0, atk),   # fo só serve no UDP
                          "v4_lo": run(0.0, atk)}
    texto = analisar(dados)
    bloco = texto.split("ORÁCULO COMBINADO — config v4")[1]
    assert "+1.000" in bloco.splitlines()[1] and "PASSA" in bloco


def test_gemeo_do_a0_mede_o_ruido_e_o_ritmo(tmp_path):
    a, g = tmp_path / "runs_mc_v4" / "w0", tmp_path / "runs_mc_v4_gemeos" / "w0"
    for sid in ("s1", "s2"):
        _run(a, sid, "00", "nothing", LIMPO)
        _run(a, sid, "A0", "nothing", ATAQUE)
        _run(g, sid, "A0", "nothing", ATAQUE)
    dados = carregar([a.parent, g.parent])
    assert "A0g" in dados["s1"] and dados["s1"]["A0"]["sla"] == dados["s1"]["A0g"]["sla"]
    assert "GÊMEOS (2): ruído por janela dp 0.000" in analisar(dados)
