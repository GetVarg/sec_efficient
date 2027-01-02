"""Fases em janelas inteiras (v4): ataque do tamanho do cenário, início por repetição, sem frações."""
import random

import pytest

from coord_seg_sla.experiments.scenarios import fases_em_janelas, windows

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
