"""Fases em janelas inteiras (C2) e análise do piloto de tempo, sem rede."""
import csv
import json
import random

import pytest

from coord_seg_sla.experiments.scenarios import fases_em_janelas, windows
from scripts.piloto_tempo import analisar, carregar
from tests.test_recalcular_sla import ATAQUE, LIMPO, _run

PLANO = {"antes": [1, 2], "durante": [3, 6], "depois_min": 2}


def test_fases_inteiras_com_folga_antes_e_depois():
    vistos = set()
    for k in range(200):
        f = fases_em_janelas(PLANO, 2.5, random.Random(k), random.Random(1000 + k))
        js = list(windows(f, 2.5))
        assert all(l == 2.5 for _, l in js)                       # sem janela fracionária
        nomes = [n for n, _ in js]
        assert 1 <= nomes.count("antes") <= 2 and 3 <= nomes.count("durante") <= 6 and nomes.count("depois") >= 2
        assert len(nomes) == 2 + nomes.count("durante") + 2         # antes_máx + durante + depois_min
        vistos.add(nomes.count("durante"))
    assert vistos == {3, 4, 5, 6}


def test_duracao_do_ataque_e_do_cenario_e_o_inicio_da_repeticao():
    a = fases_em_janelas(PLANO, 2.5, random.Random(7), random.Random(1))
    b = fases_em_janelas(PLANO, 2.5, random.Random(7), random.Random(2))
    assert a[1] == b[1]                                              # mesma duração do ataque
    with pytest.raises(ValueError):
        fases_em_janelas({"antes": [0, 1], "durante": [3, 6], "depois_min": 2}, 2.5, random.Random(), random.Random())


def _fases(pasta, fases):
    f = pasta / "steps.csv"
    linhas = list(csv.DictReader(f.open()))
    for r, fase in zip(linhas, fases):
        res = json.loads(r["resources"])
        res["phase"] = fase
        res["cadence_late_s"] = 0.0
        r["resources"] = json.dumps(res)
    with f.open("w", newline="") as s:
        w = csv.DictWriter(s, fieldnames=list(linhas[0]))
        w.writeheader()
        w.writerows(linhas)


def test_analisar_le_bracos_e_gemeos(tmp_path):
    raiz = tmp_path / "runs_pt"
    fases = ["antes"] * 10
    for braco in ("c2", "c3"):
        for k in range(4):
            sid = f"s{k}"
            _fases(_run(raiz / braco / "w0", sid, "00", "nothing", LIMPO), fases)
            _fases(_run(raiz / braco / "w0", sid, "A0", "nothing", ATAQUE), fases)
            _fases(_run(raiz / f"{braco}_gemeos" / "w0", sid, "A0", "nothing", ATAQUE), fases)
            _fases(_run(raiz / braco / "w0", sid, "AD", "forte_ph", LIMPO, acao="port_hopping"), fases)
    dados = carregar([raiz])
    assert set(dados) == {"c2", "c3"} and len(dados["c2"]) == 4 and "A0g" in dados["c2"]["s0"]
    texto = analisar(dados, ref_efeito=0.1)
    assert "braço c2" in texto and "agiu em 100%" in texto and "OK     (b)" in texto and "VEREDITO" in texto
