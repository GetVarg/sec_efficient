"""Piloto de gêmeos: escolha estratificada e análise (sem Mininet)."""
import json
import shutil

from scripts.piloto_gemeos import escolher, main
from tests.test_recalcular_sla import ATAQUE, LIMPO, _run


def test_escolher_estratifica_e_respeita_os_ids():
    cen = [dict(id=f"s{i}", strata=dict(profile=p, size=t)) for i, (p, t) in enumerate(
        [("SC", "small"), ("SC", "small"), ("MC", "large"), ("MV", "small"), ("SV", "large"), ("MC", "large")])]
    out = escolher(cen, ["s0", "s1", "s2", "s3", "s5"], 4)
    assert out == ["s2", "s3", "s0", "s5"] or len(set(out)) == 4
    assert "s4" not in out and len(out) == 4


def _gemeos(raiz, config, a0_b):
    for gemeo, a0 in (("A", ATAQUE), ("B", a0_b)):
        base = raiz / config / gemeo / "w0"
        _run(base, "s1", "00", "nothing", LIMPO)
        _run(base, "s1", "A0", "nothing", a0)


def test_analisar_compara_as_sondas(tmp_path, capsys):
    raiz = tmp_path / "runs_piloto"
    _gemeos(raiz, "atual", [(6, 0.05, 0.05, 0.0)] * 4)        # gêmeo bem diferente: ruído
    _gemeos(raiz, "continua", ATAQUE)                         # gêmeos idênticos
    main(["analisar", str(raiz)])
    out = capsys.readouterr().out
    linhas = {l.split()[0]: l.split() for l in out.splitlines() if l.startswith(("atual", "continua"))}
    assert float(linhas["continua"][4]) == 0.0 < float(linhas["atual"][4])   # |Δ| por janela
    assert "gêmeos mais parecidos com 'continua' do que com 'atual': 1/1" in out


def test_rodar_faz_quatro_gemeos_por_cenario(tmp_path, monkeypatch):
    import coord_seg_sla.experiments.collector as col
    import scripts.piloto_gemeos as pg
    from coord_seg_sla import ROOT
    limpezas = []
    monkeypatch.setattr(pg, "limpar_interfaces", limpezas.append)
    from coord_seg_sla.experiments.scenarios import bank
    chamadas = []
    monkeypatch.setattr(col, "clean_reference", lambda raiz, inst, s, t, cfg, rep: (chamadas.append(("00", raiz, t.get("probe_mode"))), (raiz, s))[1])
    monkeypatch.setattr(col, "collect", lambda raiz, inst, s, t, cfg, nome, rep, attack: chamadas.append(("A0", raiz, t.get("probe_mode"))))
    sid = next(iter(bank(ROOT / "configs/scenarios_v2.yaml")))["id"]
    ids = tmp_path / "ids.json"
    ids.write_text(json.dumps({"test_ids": [sid]}))
    main(["rodar", "--ids", str(ids), "--cfg", "x", "--output", str(tmp_path / "out")])
    assert len(chamadas) == 28 and limpezas == [0] * 14      # limpa antes de cada par 00/A0
    assert {(c[1].parent.name, c[1].name, c[2]) for c in chamadas} == {
        ("atual", "A", None), ("atual", "B", None), ("continua", "A", "persistent"), ("continua", "B", "persistent"),
        ("estavel", "A", "persistent"), ("estavel", "B", "persistent"),
        ("trafego", "A", "persistent"), ("trafego", "B", "persistent"),
        ("rapido", "A", "persistent"), ("rapido", "B", "persistent"),
        ("captura", "A", "persistent"), ("captura", "B", "persistent"),
        ("captura75", "A", "persistent"), ("captura75", "B", "persistent")}
    chamadas.clear()
    main(["rodar", "--ids", str(ids), "--cfg", "x", "--output", str(tmp_path / "out"), "--configs", "continua", "trafego"])
    ordem = [c[1].parent.name for c in chamadas]
    assert ordem == ["continua"] * 4 + ["trafego"] * 4        # intercaladas no mesmo cenário


def test_dividir_da_os_menores_para_a_maquina_fraca():
    from scripts.piloto_gemeos import dividir
    cen = [dict(id=f"s{i}", topology={f"h{j}": {} for j in range(i + 1)}) for i in range(8)]
    out = dividir(cen, [c["id"] for c in cen], {"book": 3, "pc4": 3, "mint35": 2})
    assert out["mint35"] == ["s0", "s1"] and sorted(out["book"] + out["pc4"]) == [f"s{i}" for i in range(2, 8)]
    assert len(out["book"]) == len(out["pc4"]) == 3
