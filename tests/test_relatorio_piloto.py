"""Relatório de decisão do piloto (scripts/relatorio_piloto.py), com gêmeos falsos."""
import csv
import json

from scripts.relatorio_piloto import carregar, gerar, main
from tests.test_diagnostico_ruido import _extras
from tests.test_recalcular_sla import ATAQUE, LIMPO, _run

RUIDOSO_00 = [(6, 0.05, 0.05, 0.0), (6, 0.05, 0.09, 0.0), (6, 0.05, 0.05, 0.0), (6, 0.05, 0.12, 0.0)]
RUIDOSO_A0 = [(6, 0.05, 0.05, 0.0), (6, 0.08, 0.45, 0.2), (2, 0.3, 0.9, 0.6), (6, 0.06, 0.05, 0.0)]


def _fase_e_atraso(pasta, atraso):
    arq = pasta / "steps.csv"
    linhas = list(csv.DictReader(arq.open()))
    for i, r in enumerate(linhas):
        res = json.loads(r["resources"])
        res["phase"] = "antes" if i < 1 else ("durante" if i < 3 else "depois")
        if atraso is not None:
            res["cadence_late_s"] = atraso
        r["resources"] = json.dumps(res)
    with arq.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(linhas[0]))
        w.writeheader()
        w.writerows(linhas)


def _piloto(raiz, n=4, nova="estavel"):
    for k in range(n):
        sid = f"c{k}"
        for config, (b00, ba0) in {"atual": (RUIDOSO_00, RUIDOSO_A0), "continua": (RUIDOSO_00, RUIDOSO_A0),
                                   nova: (LIMPO, ATAQUE)}.items():
            for gemeo, (l00, la0) in (("A", (LIMPO, ATAQUE)), ("B", (b00 if k % 2 else LIMPO, ba0))):
                base = raiz / config / gemeo / "w0"
                atraso = 0.0 if config == "estavel" else None      # só a 'estavel' tem ritmo fixo
                for var, jan in (("00", l00), ("A0", la0)):
                    p = _run(base, sid, var, "nothing", jan)
                    _extras(p, [[]] * 4, [1, 1, 1, 1])
                    _fase_e_atraso(p, atraso)


def test_estavel_reprodutivel_passa_c1_e_c2(tmp_path):
    _piloto(tmp_path / "runs_piloto")
    medidas, duracoes = carregar([tmp_path / "runs_piloto"])
    assert {c: len(m) for c, m in medidas.items()} == {"atual": 4, "continua": 4, "estavel": 4}
    rel = gerar(medidas, duracoes)
    crit = dict(rel.criterios[:2])
    assert crit["C1"] == "PASSA" and crit["C2"] == "PASSA"
    assert any("## Veredito" in l for l in rel.linhas)


def test_main_grava_relatorio(tmp_path, capsys):
    _piloto(tmp_path / "runs_piloto")
    saida = tmp_path / "rel.md"
    main([str(tmp_path / "runs_piloto"), "--saida", str(saida)])
    texto = saida.read_text()
    assert "## 1. Reprodutibilidade" in texto and "## Critérios" in texto and "C6" in texto


def test_poucos_cenarios_nao_decide(tmp_path):
    _piloto(tmp_path / "runs_piloto", n=2)
    rel = gerar(*carregar([tmp_path / "runs_piloto"]))
    assert any("Poucos cenários" in l for l in rel.linhas) and not rel.criterios


def test_resumo_curto(tmp_path, capsys):
    _piloto(tmp_path / "runs_piloto", n=4)
    main([str(tmp_path / "runs_piloto"), "--saida", str(tmp_path / "r.md"), "--resumo"])
    out = capsys.readouterr().out
    assert "RUÍDO ENTRE GÊMEOS" in out and "CRITÉRIOS" in out and "Veredito" in out
    assert "## 3. Fidelidade" not in out and "## 3. Fidelidade" in (tmp_path / "r.md").read_text()


def test_config_trafego_sem_ritmo_fixo(tmp_path):
    _piloto(tmp_path / "runs_piloto", n=4, nova="trafego")
    medidas, duracoes = carregar([tmp_path / "runs_piloto"])
    rel = gerar(medidas, duracoes, nova="trafego")
    assert "C6" not in dict(rel.criterios)                   # não se aplica: não conta contra
    assert any("não se aplica" in l for l in rel.linhas)
    assert dict(rel.criterios[:2]) == {"C1": "PASSA", "C2": "PASSA"}
    assert any("trafego / continua" in l for l in rel.linhas)


def test_previa_com_poucos_cenarios_mostra_ruido(tmp_path, capsys):
    _piloto(tmp_path / "runs_piloto", n=2, nova="trafego")
    main([str(tmp_path / "runs_piloto"), "--saida", str(tmp_path / "r.md"), "--nova", "trafego", "--resumo"])
    out = capsys.readouterr().out
    assert "Poucos cenários" in out and "PRÉVIA" in out and "| trafego | 2 |" in out
    assert "Cenários já completos nas duas" in out


def test_modo_nao_piorar_para_a_rapido(tmp_path):
    """Na 'rapido' (só velocidade), o ruído só não pode piorar: C1/C2 com limite 1,2 e C1b do A0."""
    import scripts.relatorio_piloto as rp
    m = [dict(sid=f"s{i}", tipo="SYN", tamanho="large", perfil="SC", maquina="book", ruido_00=0.3 * (-1) ** i, ruido_a0=0.5 * (-1) ** i, sinal=0.4,
              jan_a0=[("antes", 0.05), ("durante", 0.09), ("depois", 0.1)], jan_00=[0.05],
              fid=dict(lat=[0.02], util=[0.1], n=[5], vazias=0, total=4), atrasos=[0.0])
         for i in range(6)]
    rel = rp.gerar({"trafego": m, "rapido": m, "atual": m}, {}, nova="rapido", base_cfg="trafego", modo="nao_piorar")
    crit = dict(rel.criterios)
    assert crit["C1"] == "PASSA" and crit["C1b"] == "PASSA" and crit["C2"] == "PASSA"
