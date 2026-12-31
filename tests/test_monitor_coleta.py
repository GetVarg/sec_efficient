"""Monitor da coleta v3: progresso e ruído dos gêmeos de controle (sem Mininet)."""
import json

from scripts.monitor_coleta import julgar, main, medir
from tests.test_recalcular_sla import ATAQUE, LIMPO, _run


def _cenario(raiz, sid, a0_gemeo, completo=True):
    w = raiz / "runs_v3" / "w0"
    _run(w, sid, "00", "nothing", LIMPO)
    _run(w, sid, "A0", "nothing", ATAQUE)
    for rep in range(3 if completo else 1):
        _run(w, sid, "AD", "mixture", ATAQUE, rep=rep)
    if a0_gemeo is not None:
        g = raiz / "runs_v3_gemeos" / "w0"
        _run(g, sid, "00", "nothing", LIMPO)
        _run(g, sid, "A0", "nothing", a0_gemeo)


def test_medir_conta_completos_e_ruido_dos_gemeos(tmp_path):
    _cenario(tmp_path, "s1", ATAQUE)                                  # gêmeo idêntico: ruído 0
    _cenario(tmp_path, "s2", LIMPO)                                   # gêmeo sem o efeito do ataque: ruído grande
    _cenario(tmp_path, "s3", None, completo=False)                    # sem gêmeo e ainda rodando
    m = medir(tmp_path / "runs_v3", tmp_path / "runs_v3_gemeos")
    assert (m["cenarios_completos"], m["cenarios_iniciados"]) == (2, 3)
    g = {x["sid"]: x for x in m["gemeos"]}
    assert set(g) == {"s1", "s2"} and g["s1"]["ruido_a0"] == 0.0 < g["s2"]["ruido_a0"]
    assert g["s1"]["ruido_00"] == 0.0 and g["s1"]["sinal"] > 0


def test_juntar_imprime_tabela_e_veredito(tmp_path, capsys):
    _cenario(tmp_path, "s1", ATAQUE)
    main(["medir", "--raiz", str(tmp_path / "runs_v3"), "--maquina", "book"])
    j = tmp_path / "book.json"
    j.write_text(capsys.readouterr().out)
    fila = tmp_path / "fila.json"
    fila.write_text(json.dumps(dict(total={"done": 1, "pending": 499}, por_maquina={"book": {"done": 1}})))
    main(["juntar", str(j), str(tmp_path / "nao_existe.json"), "--fila", str(fila)])
    out = capsys.readouterr().out
    assert "book" in out and "fila v3: done=1, pending=499" in out and "VEREDITO: POUCOS" in out


def test_julgar_pela_mediana_robusta():
    g = lambda r: [dict(ruido_a0=x) for x in r]
    assert julgar(g([0.4, -0.4] * 3)) == "OK"                       # mediana 0,40 ≤ 1,15 × 0,452
    assert julgar(g([0.6, -0.6] * 3)) == "ATENÇÃO"                  # 0,60
    assert julgar(g([0.9, -0.9] * 3)) == "ALERTA"                   # 0,90 > 1,5 × 0,452
    assert julgar(g([0.3, -0.3, 0.3, -0.3, 3.0, -3.0])) == "OK"     # dois pares fora da curva não mandam
    assert julgar(g([5.0])) == "POUCOS"


def test_causas_mostra_correlacao():
    from scripts.monitor_coleta import causas, spearman
    assert round(spearman([1, 2, 3, 4], [10, 20, 30, 40]), 6) == 1.0
    g = [dict(ruido_a0=i / 10, carga=i / 20, atraso=0.5, hosts=10) for i in range(10)]
    linhas = "\n".join(causas(g))
    assert "carga da CPU" in linhas and "ρ = +1.00 (forte" in linhas


def test_ritmo_usa_so_o_tempo_que_a_coleta_ja_rodou(tmp_path):
    import os, time
    _cenario(tmp_path, "s1", None)
    agora = time.time()
    for pronto in (tmp_path / "runs_v3").glob("w0/*/pronto"):
        os.utime(pronto, (agora - 3600, agora - 3600))          # tudo terminou há 1 h
    m = medir(tmp_path / "runs_v3", tmp_path / "runs_v3_gemeos", agora=agora)
    assert m["janela_h"] == 1.0 and m["por_hora"] == 1.0        # 1 cenário em 1 h, não 1 em 3 h
    m = medir(tmp_path / "runs_v3", tmp_path / "runs_v3_gemeos", agora=agora - 3000)
    assert m["por_hora"] is None                                 # < 30 min de coleta: cedo


def test_carga_da_cpu_nas_janelas(tmp_path):
    import csv, json
    _cenario(tmp_path, "s1", None)
    for pasta in (tmp_path / "runs_v3").glob("w0/*/pronto"):
        linhas = list(csv.DictReader((pasta / "steps.csv").open()))
        for l in linhas:
            res = json.loads(l["resources"])
            res.update(load1=12.0, cpus=8)                        # carga 1,5× os núcleos
            l["resources"] = json.dumps(res)
        with (pasta / "steps.csv").open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(linhas[0]))
            w.writeheader()
            w.writerows(linhas)
    m = medir(tmp_path / "runs_v3", tmp_path / "runs_v3_gemeos")
    assert m["carga"] == 1.5 and m["sobrecarga"] == 1.0
    from scripts.monitor_coleta import tabela
    m["maquina"] = "pc4"
    assert "CPU disputada em 100%" in tabela({"pc4": m})
