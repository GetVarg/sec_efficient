"""Efeito da defesa janela a janela (scripts/efeito_por_janela.py), com dados sintéticos."""
import random

from scripts.efeito_por_janela import tabela

FASES = ["antes", "durante", "durante", "depois", "depois", "depois"]


def _a0(rng):
    return [rng.gauss(0, 0.1) - (0.3 if f == "durante" else 0) for f in FASES]


def test_efeito_so_na_segunda_janela_do_ataque():
    rng = random.Random(3)
    runs, gemeos = {}, {}
    for k in range(200):
        a0 = _a0(rng)
        runs[f"s{k}"] = {("A0", 0): (a0, FASES, ["NOTHING"] * 6)}
        for r in range(3):
            acoes = ["NOTHING", "NOTHING", "port_hopping", "NOTHING", "NOTHING", "NOTHING"]
            ad = [x + rng.gauss(0, 0.1) * 2 ** 0.5 for x in a0]      # ruído de outro run
            ad[2] += 0.25                                           # a defesa só pega a 2ª janela do ataque
            runs[f"s{k}"][("AD", r)] = (ad, FASES, acoes)
        if k % 4 == 0:
            gemeos[f"s{k}"] = {("A0", 0): ([x + rng.gauss(0, 0.1) * 2 ** 0.5 for x in a0], FASES, ["NOTHING"] * 6)}
    texto = tabela(runs, gemeos)
    assert "janelas com média de AD−A0 diferente de zero (IC 95%): 3 (durante, +0.2" in texto
    linha3 = [l for l in texto.splitlines() if l.strip().startswith("3 ")][0]
    assert "100%" in linha3


def test_reps_filtra_a_semente():
    rng = random.Random(5)
    a0 = _a0(rng)
    runs = {"s": {("A0", 0): (a0, FASES, ["NOTHING"] * 6),
                  ("AD", 0): ([x + 0.01 for x in a0], FASES, ["NOTHING"] * 6),
                  ("AD", 1): ([x + 1.0 for x in a0], FASES, ["NOTHING"] * 6)}}
    so0 = tabela(runs, {}, {0})
    assert "+0.010" in so0 and "+1.000" not in so0


def test_por_duracao_separa_pelo_numero_de_janelas_de_ataque():
    from scripts.efeito_por_janela import por_duracao
    curto = ["antes", "durante", "depois", "depois", "depois", "depois"]
    runs = {"s1": {("A0", 0): ([0.0] * 6, curto, ["NOTHING"] * 6), ("AD", 0): ([0.1] * 6, curto, ["NOTHING"] * 6)},
            "s2": {("A0", 0): ([0.0] * 6, FASES, ["NOTHING"] * 6), ("AD", 0): ([0.2] * 6, FASES, ["NOTHING"] * 6)}}
    texto = por_duracao(runs, {})
    assert "        1                1     +0.600" in texto and "        2                1     +1.200" in texto
