"""Teste da fórmula do SLA (scripts/testar_metrica.py) com gêmeos que diferem só perto do limite."""
from scripts.testar_metrica import carregar_validacao, escolher, main, parte1
from tests.test_recalcular_sla import LIMPO, _run


def _validacao(raiz, n=8):
    for k in range(n):
        sid = f"s{k}"
        ataque = 0.2 + 0.07 * k                       # tamanho do ataque varia entre cenários
        acima, abaixo = 0.1005, 0.0995                  # 0,5 ms acima/abaixo do limite (0,1 s)
        x_a0, x_gemeo = (acima, abaixo) if k % 2 else (abaixo, acima)   # só um dos gêmeos cruza o limite
        a0 = [(6, 0.05, 0.05, 0.0), (6, 0.08, ataque, 0.0), (6, 0.06, x_a0, 0.0), (6, 0.05, 0.05, 0.0)]
        gemeo = a0[:2] + [(6, 0.06, x_gemeo, 0.0), (6, 0.05, 0.05, 0.0)]
        _run(raiz, sid, "00", "nothing", LIMPO)
        _run(raiz, sid, "A0", "nothing", a0)
        _run(raiz, sid, "AD", "dt_iter2", gemeo)       # não agiu (NOTHING): é o A0 rodado de novo


def test_suave_elimina_os_saltos_do_limite(tmp_path):
    _validacao(tmp_path / "w0")
    dados = carregar_validacao([tmp_path])
    assert len(dados) == 8 and all(len(c["gemeos"]) == 1 for c in dados.values())
    res, n_cen, n_pares = parte1(dados, reps=300)
    assert (n_cen, n_pares) == (8, 8)
    assert res["V2"]["ruido"] < 0.2 * res["V0"]["ruido"]          # o salto binário some na versão suave
    assert res["V1"]["snr"] > 1.5 * res["V0"]["snr"] and res["V1"]["spearman"] >= 0.8
    assert res["V1"]["saltos"] < res["V0"]["saltos"]
    assert escolher(res) == "V1"           # V2/V4 têm SNR maior mas mudam a ordem dos cenários (Spearman < 0,8)


def test_main_grava(tmp_path, capsys):
    _validacao(tmp_path / "w0")
    saida = tmp_path / "t.md"
    main(["--validacao", str(tmp_path), "--saida", str(saida)])
    texto = saida.read_text()
    assert "Parte 1" in texto and "Escolhida:" in texto and "| V4 |" in texto


def test_parte2_com_piloto(tmp_path):
    from tests.test_relatorio_piloto import _piloto
    import scripts.relatorio_piloto as rp
    _validacao(tmp_path / "val" / "w0")
    _piloto(tmp_path / "runs_piloto", n=4, nova="trafego")
    antes = rp.CFG
    saida = tmp_path / "t.md"
    main(["--validacao", str(tmp_path / "val"), "--piloto", str(tmp_path / "runs_piloto"), "--saida", str(saida)])
    texto = saida.read_text()
    assert "Parte 2" in texto and "Fórmula V0 — 'trafego' contra a 'continua'" in texto
    assert "Fórmula V1 — 'trafego'" in texto and "CRITÉRIOS" in texto
    assert rp.CFG is antes                    # não deixa a fórmula trocada para quem usar depois


def test_sinal_zero_em_metade_dos_cenarios_nao_quebra(tmp_path):
    """Muitos cenários sem dano do ataque (sinal 0) não podem derrubar o bootstrap."""
    _validacao(tmp_path / "w0", n=4)
    for k in range(4, 10):                     # ataque que não estraga nada: A0 = 00
        sid = f"z{k}"
        _run(tmp_path / "w0", sid, "00", "nothing", LIMPO)
        _run(tmp_path / "w0", sid, "A0", "nothing", LIMPO)
        _run(tmp_path / "w0", sid, "AD", "dt_iter2", LIMPO)
    res, n_cen, _ = parte1(carregar_validacao([tmp_path]), reps=300)
    assert n_cen == 10 and all(r["snr"] == r["snr"] for r in res.values())
