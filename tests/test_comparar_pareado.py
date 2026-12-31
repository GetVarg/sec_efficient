"""Comparação pareada (scripts/comparar_pareado.py): métricas, confronto e teste do sinal."""
import collections

import pytest

from scripts.comparar_pareado import confronto, media_aparada, metricas_run, por_cenario, p_sinal


def _t(mag, dur, sla, op):
    return {"c_mag": mag, "c_dur": dur, "sla": sla, "op": op}


def test_metricas_run_rho_e_decomposicao():
    a0 = _t([1.0, 1.0], [0.0, 0.0], [-0.4, -0.4], [0.0, 0.0])
    ad = _t([0.5, 0.5], [0.0, 0.0], [-0.2, -0.2], [0.1, 0.0])
    m = metricas_run(ad, a0, ["block", "NOTHING"])
    assert m["rho"] == pytest.approx(0.5)
    assert m["dsla"] == pytest.approx(0.4) and m["dop"] == pytest.approx(0.1)
    assert m["n_acoes"] == 1 and m["tipos"] == collections.Counter(block=1)


def test_rho_indefinido_sem_dano_no_a0():
    z = _t([0.0], [0.0], [0.0], [0.0])
    assert metricas_run(z, z, ["NOTHING"])["rho"] is None


def test_por_cenario_media_das_reps():
    r1 = dict(dsla=1.0, dop=0.0, harm=2.0, harm_a0=4.0, n_acoes=1, rho=0.5, tipos=collections.Counter(a=1))
    r2 = dict(dsla=3.0, dop=1.0, harm=4.0, harm_a0=4.0, n_acoes=3, rho=None, tipos=collections.Counter(a=2))
    c = por_cenario([r1, r2])
    assert c["dsla"] == 2.0 and c["n_acoes"] == 2 and c["rho"] == 0.5 and c["tipos"]["a"] == 3


def test_p_sinal():
    assert p_sinal(0, 0) == 1.0
    assert p_sinal(5, 5) == 1.0
    assert p_sinal(10, 0) == pytest.approx(2 / 1024)


def test_confronto_pareado_e_direcao():
    a = {"s1": {"harm": 1.0}, "s2": {"harm": 2.0}, "s3": {"harm": 3.0}, "so_a": {"harm": 0.0}}
    b = {"s1": {"harm": 2.0}, "s2": {"harm": 2.0}, "s3": {"harm": 1.0}}
    c = confronto(a, b, "harm", maior_melhor=False)   # menos dano é melhor
    assert (c["n"], c["vitorias"], c["empates"], c["derrotas"]) == (3, 1, 1, 1)


def test_media_aparada_ignora_extremos():
    assert media_aparada([-50.0] + [0.1] * 8 + [0.2], frac=0.10) == pytest.approx(0.1)


def test_ponta_a_ponta_com_runs(tmp_path, capsys):
    from tests.test_selecionar_melhores_reps import _run
    from scripts.comparar_pareado import carregar, main
    import sys
    raiz = tmp_path / "w0"
    for sid, dano_a0 in (("s1", 3), ("s2", 3)):
        _run(raiz, sid, "A0", [0, dano_a0, dano_a0, dano_a0], "nothing")
        _run(raiz, sid, "AD", [0, 1, 1, 1], "dt_iter2")          # contém
        _run(raiz, sid, "AD", [0, 3, 3, 3], "dt_best2")          # empata com o A0
        for k in range(3):
            _run(raiz, sid, "AD", [0, 2, 2, 2], "mixture", rep=k)
    politicas, strata = carregar([tmp_path])
    assert set(politicas) == {"dt_iter2", "dt_best2", "mixture"} and set(strata) == {"s1", "s2"}
    assert all(politicas["dt_iter2"][s]["rho"] > politicas["mixture"][s]["rho"] > 0 for s in ("s1", "s2"))
    sys.argv = ["comparar_pareado.py", str(tmp_path)]
    main()
    saida = capsys.readouterr().out
    assert "dt_iter2 × mixture" in saida and "dt_iter2 vence 2, empata 0, perde 0" in saida


def test_min_sinal_filtra_cenarios_com_ataque_visivel(tmp_path, capsys):
    from tests.test_selecionar_melhores_reps import _run
    from scripts.comparar_pareado import main, sinais_ataque
    import sys
    raiz = tmp_path / "w0"
    for sid, dano in (("forte", 3), ("fraco", 0.05)):
        _run(raiz, sid, "00", [0, 0, 0, 0], "nothing")
        _run(raiz, sid, "A0", [0, dano, dano, dano], "nothing")
        _run(raiz, sid, "AD", [0, 1, 1, 1], "dt_iter2")
    sinais = sinais_ataque([tmp_path])
    assert sinais["forte"] > 0.5 > sinais["fraco"] >= 0
    sys.argv = ["comparar_pareado.py", str(tmp_path), "--min-sinal", "0.5"]
    main()
    out = capsys.readouterr().out
    assert "ficam 1 cenários" in out and "[dt_iter2]  1 cenários" in out
