"""Teste de aprendibilidade (scripts/aprendibilidade.py), com dados sintéticos."""
import random

from scripts.aprendibilidade import TIPOS, analisar, carregar, veredito
from tests.test_recalcular_sla import ATAQUE, _run


def _sintetico(efeito, n_cen=60, ruido=0.2, seed=1):
    """bw_increase vale `efeito` no ataque 'udp' e nada no 'syn'; as outras ações não valem nada."""
    rng = random.Random(seed)
    runs = []
    for c in range(n_cen):
        ataque = "udp" if c % 2 else "syn"
        for rep in range(3):
            tipo = rng.choice(["NOTHING", "bw_increase", "redirect", "port_hopping"])
            cont = [0] * len(TIPOS)
            if tipo != "NOTHING":
                cont[TIPOS.index(tipo)] = rng.randint(1, 3)
            y = rng.gauss(0, ruido) + (efeito if (ataque == "udp" and tipo == "bw_increase") else 0.0)
            runs.append(dict(sid=f"s{c}", politica="mixture", rep0=rep == 0, ataque=ataque, y=y,
                             cont=cont, dominante=tipo))
    return runs


def test_acao_que_funciona_e_aprendivel():
    m = analisar(_sintetico(0.6), perms=60)
    assert veredito(m) == "APRENDÍVEL" and m["r2"] > 0 and m["ganho"] > 0.2 and m["teto"] > 0.2


def test_so_ruido_nao_e_aprendivel():
    m = analisar(_sintetico(0.0), perms=60)
    assert veredito(m) in ("NÃO", "FRACO") and m["p_r2"] > 0.01


def test_carregar_pareia_com_o_a0(tmp_path):
    w = tmp_path / "w0"
    _run(w, "s1", "A0", "nothing", ATAQUE)
    _run(w, "s1", "AD", "mixture", ATAQUE, rep=0)                                  # não agiu: y = 0
    _run(w, "s1", "AD", "mixture", ATAQUE[:1] + [(6, 0.05, 0.05, 0.0)] * 3, rep=1, acao="bw_increase:a")
    _run(w, "s1", "AD", "dt", ATAQUE, rep=0)
    runs = carregar([tmp_path], ["mixture"])
    assert [r["politica"] for r in runs if not r["analise"]] == ["dt"]     # lido só para medir o ruído
    runs = [r for r in runs if r["analise"]]
    por = {r["rep0"]: r for r in runs}
    assert len(runs) == 2 and por[True]["y"] == 0 and por[True]["dominante"] == "NOTHING"
    assert por[False]["y"] > 0 and por[False]["dominante"] == "bw_increase"
    assert por[False]["cont"][TIPOS.index("bw_increase")] == 3


def test_ruido_vem_dos_parados_de_qualquer_politica():
    runs = _sintetico(0.6)
    for r in runs:
        r["analise"] = True
    sem = [dict(r, politica="dt", analise=False, dominante="NOTHING", cont=[0] * len(TIPOS)) for r in runs[:30]]
    mix = [r for r in runs if r["dominante"] != "NOTHING"]
    m = analisar(mix + sem, perms=20)
    assert m["parados"] == 30 and m["n"] == len(mix) and m["dp_ruido"] == m["dp_ruido"]   # não é nan


def test_com_modo_gravado_testa_so_as_sorteadas(tmp_path):
    import csv, json
    w = tmp_path / "w0"
    _run(w, "s1", "A0", "nothing", ATAQUE)
    pasta = _run(w, "s1", "AD", "mixture", ATAQUE[:1] + [(6, 0.05, 0.05, 0.0)] * 3, acao="bw_increase:a")
    linhas = list(csv.DictReader((pasta / "steps.csv").open()))
    for i, l in enumerate(linhas):                       # passo 1 sorteado; passos 2 e 3 vieram das regras
        res = json.loads(l["resources"])
        res["policy_mode"] = "random" if i == 1 else "rules"
        l["resources"] = json.dumps(res)
    with (pasta / "steps.csv").open("w", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=list(linhas[0]))
        wr.writeheader()
        wr.writerows(linhas)
    k = TIPOS.index("bw_increase")
    r = carregar([tmp_path], ["mixture"])[0]                           # padrão: todas as ações
    assert r["modo_gravado"] and r["cont"][k] == 3 and r["controle"][k] == 0
    r = carregar([tmp_path], ["mixture"], so_sorteadas=True)[0]        # opcional: só as sorteadas
    assert r["cont"][k] == 1 and r["controle"][k] == 2 and r["agiu"]
