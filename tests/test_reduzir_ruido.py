"""Regras de soma das janelas contra o ruído (scripts/reduzir_ruido.py), com dados sintéticos."""
import random

from scripts.reduzir_ruido import ajustar_cruzado, medir, nota, relatorio

FASES = ["antes", "durante", "durante", "depois", "depois", "depois"]
CEN = {"strata": {"attack_type": "X"}}


def _run(rng, ataque, efeito=0.0):
    """Ruído = um pico raro e grande numa janela qualquer + ruído pequeno; ataque = dano nas janelas 'durante'."""
    t = [rng.gauss(0, 0.02) for _ in FASES]
    if rng.random() < 0.5:
        t[rng.randrange(len(t))] -= 0.5
    if ataque:
        t = [x - (0.3 - efeito if f == "durante" else 0) for x, f in zip(t, FASES)]
    return (t, FASES, CEN)


def _dados(n=120, seed=1):
    rng = random.Random(seed)
    runs, gemeos = {}, {}
    for k in range(n):
        s = f"s{k}"
        runs[s] = {("00", 0): _run(rng, False), ("A0", 0): _run(rng, True),
                   **{("AD", r): _run(rng, True, rng.gauss(0, 0.15)) for r in range(3)}}
        if k % 2 == 0:
            gemeos[s] = {("A0", 0): _run(rng, True)}
    return runs, gemeos


def test_regras_basicas():
    par = {"c": 0.2, "pesos": {"antes": 0.0, "durante": 1.0, "depois": 0.5}}
    t = [-0.1, -0.5, 0.0, -0.2, 0.0, 0.1]
    assert abs(nota(t, FASES, "atual", par) - (-0.7)) < 1e-9
    assert abs(nota(t, FASES, "sem_antes", par) - (-0.6)) < 1e-9
    assert abs(nota(t, FASES, "teto", par) - (-0.1 - 0.2 + 0 - 0.2 + 0 + 0.1)) < 1e-9
    assert abs(nota(t, FASES, "pesos_fase", par) - (-0.5 + 0.5 * (-0.2 + 0.1))) < 1e-9


def test_picos_isolados_sao_cortados_e_o_ataque_fica():
    runs, gemeos = _dados()
    par = ajustar_cruzado(runs, gemeos)
    assert par[0]["pesos"]["durante"] == 1.0 and par[0]["pesos"]["antes"] < 0.5
    res = medir(runs, gemeos, par)
    assert res["pesos_fase"]["ruido"] < 0.8 * res["atual"]["ruido"]
    assert res["pesos_fase"]["snr"] > 1.2 * res["atual"]["snr"]
    texto = relatorio(res, par)
    assert res["pesos_fase"]["teto"] > res["atual"]["teto"] > 0      # a ação (nas janelas do ataque) aparece mais
    assert "ACEITA" in texto and "critério de aceite" in texto
