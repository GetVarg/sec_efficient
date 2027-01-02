"""Revisão dos dados antes do treino (scripts/validar_coleta.py)."""
import csv
import json

from scripts.validar_coleta import validar
from tests.test_recalcular_sla import ATAQUE, LIMPO, _run


def _com_modo(pasta):
    """Marca o modo da mixture em cada janela (como a coleta v3 grava)."""
    f = pasta / "steps.csv"
    linhas = list(csv.DictReader(f.open()))
    for r in linhas:
        res = json.loads(r["resources"])
        res["policy_mode"] = "random"
        r["resources"] = json.dumps(res)
    with f.open("w", newline="") as s:
        w = csv.DictWriter(s, fieldnames=list(linhas[0]))
        w.writeheader()
        w.writerows(linhas)


def _cenario(raiz, sid, reps=3):
    _run(raiz, sid, "00", "nothing", LIMPO)
    _run(raiz, sid, "A0", "nothing", ATAQUE)
    for r in range(reps):
        _com_modo(_run(raiz, sid, "AD", "mixture", ATAQUE, rep=r))


def _split(tmp_path, **kw):
    f = tmp_path / "split.json"
    f.write_text(json.dumps(kw))
    return f


def test_dados_limpos_aprovados(tmp_path):
    a = tmp_path / "book" / "runs_v3" / "w0"
    _cenario(a, "s1")
    texto, ok = validar([a.parent], _split(tmp_path, train=["s1"], val=["s2"], test=["s3"]), reps=3)
    assert ok, texto
    assert "1/1 cenários de treino completos" in texto and "APROVADO" in texto


def test_incompleto_duplicata_e_vazamento_reprovam(tmp_path):
    a, b = tmp_path / "book" / "runs_v3" / "w0", tmp_path / "pc4" / "runs_v3" / "w0"
    _cenario(a, "s1")
    _cenario(a, "s2", reps=1)
    _run(b, "s1", "00", "nothing", LIMPO)                       # duplicata em outra máquina
    texto, ok = validar([a.parent, b.parent], _split(tmp_path, train=["s1", "s2"], val=["s2"], test=[]), reps=3)
    assert not ok
    assert "FALHOU C1 completo" in texto and "FALHOU C2 duplicata" in texto and "FALHOU C3 split" in texto
    assert "incompleto: s2" in texto and "REPROVADO" in texto


def test_ad_sem_modo_reprova(tmp_path):
    a = tmp_path / "book" / "runs_v3" / "w0"
    _run(a, "s1", "00", "nothing", LIMPO)
    _run(a, "s1", "A0", "nothing", ATAQUE)
    _run(a, "s1", "AD", "mixture", ATAQUE)
    texto, ok = validar([a.parent], _split(tmp_path, train=["s1"], val=[], test=[]), reps=1)
    assert not ok and "FALHOU C8 política" in texto


def test_aprendibilidade_ignora_gemeo_sem_arquivos(tmp_path):
    """Um pronto/ vazio (cópia parcial) entre os gêmeos não derruba o cálculo do ruído."""
    from scripts.aprendibilidade import ruido_gemeos
    p, g = tmp_path / "runs_v3" / "w0", tmp_path / "gemeos" / "w0"
    _run(p, "s1", "A0", "nothing", ATAQUE)
    _run(g, "s1", "A0", "nothing", ATAQUE)
    _run(p, "s2", "A0", "nothing", ATAQUE)
    (g / "s2-A0-nothing-r0" / "pronto").mkdir(parents=True)          # vazio
    assert ruido_gemeos([p.parent], [g.parent]) == [0.0]


def test_custo_ataque_por_estrato(tmp_path):
    from scripts.custo_ataque import custos, relatorio
    a = tmp_path / "runs_v3" / "w0"
    for sid, a0 in (("s1", ATAQUE), ("s2", LIMPO)):
        _run(a, sid, "00", "nothing", LIMPO)
        _run(a, sid, "A0", "nothing", a0)
    linhas = custos([a.parent])
    assert sorted(round(x["custo"], 3) > 0.306 for x in linhas) == [False, True]
    texto = relatorio(linhas)
    assert "2 cenários" in texto and "50% abaixo do ruído" in texto and "nem chega a violar" in texto


def test_aprendibilidade_pareia_com_o_a0_da_mesma_rep(tmp_path):
    """Com o A0 da rep 1 coletado, o AD r1 é comparado com ele (mesma semente), não com o A0 r0."""
    from scripts.aprendibilidade import carregar
    a = tmp_path / "runs_v3" / "w0"
    _run(a, "s1", "A0", "nothing", ATAQUE)
    _run(a, "s1", "A0", "nothing", LIMPO, rep=1)
    _run(a, "s1", "AD", "mixture", LIMPO, rep=0)
    _run(a, "s1", "AD", "mixture", LIMPO, rep=1)
    runs = {r["politica"] + str(r["rep0"]): r for r in carregar([a.parent])}
    assert runs["mixtureFalse"]["mesma_semente"] and abs(runs["mixtureFalse"]["y"]) < 1e-9   # LIMPO − LIMPO
    assert runs["mixtureTrue"]["y"] > 0                                                    # LIMPO − ATAQUE
    so0 = carregar([a.parent], reps={0})
    assert len(so0) == 1 and so0[0]["rep0"]


def test_regra_v4_do_paralelismo():
    from scripts.monitor_coleta import regra_v4
    g = lambda *v: [dict(ruido_a0=x) for x in v]
    linhas = regra_v4({"book": dict(gemeos=g(0.2, -0.3, 0.25), ritmo_estourado=0.01),
                       "pc4": dict(gemeos=g(0.5, -0.6, 0.4), ritmo_estourado=0.0),
                       "mint35": dict(gemeos=g(0.1), ritmo_estourado=0.09),
                       "x": dict(gemeos=[], ritmo_estourado=None)})
    texto = "\n".join(linhas)
    assert "book" in texto and "OK, pode manter" in [l for l in linhas if "book" in l][0]
    assert "VOLTAR PARA 1" in [l for l in linhas if "pc4" in l][0]
    assert "ritmo 9%" in [l for l in linhas if "mint35" in l][0] and "VOLTAR" in [l for l in linhas if "mint35" in l][0]
    assert "ainda sem gêmeos" in [l for l in linhas if l.strip().startswith("x")][0]
