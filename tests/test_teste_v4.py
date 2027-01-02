"""Conferência do teste rápido da v4, sem rede."""
import csv
import json

from scripts import teste_v4
from tests.test_recalcular_sla import ATAQUE, LIMPO, _run

FASES = ["antes", "durante", "durante", "durante", "depois", "depois", "depois", "depois"]


def _marcar(pasta, acoes=None):
    f = pasta / "steps.csv"
    linhas = list(csv.DictReader(f.open()))
    for i, r in enumerate(linhas):
        res = json.loads(r["resources"])
        res["phase"], res["cadence_late_s"] = FASES[i % len(FASES)], 0.0
        r["resources"] = json.dumps(res)
        if acoes and i in acoes:
            a = json.loads(r["action"])
            a["action_type"] = acoes[i]
            r["action"] = json.dumps(a)
    with f.open("w", newline="") as s:
        w = csv.DictWriter(s, fieldnames=list(linhas[0]))
        w.writeheader()
        w.writerows(linhas)


def test_conferir_aprova_e_reprova(tmp_path, monkeypatch):
    monkeypatch.setattr(teste_v4.socket, "gethostname", lambda: "BOOK-H6JGR19NR1")
    raiz = tmp_path / "runs_teste_v4" / "w0"
    _marcar(_run(raiz, "s1", "00", "nothing", LIMPO + LIMPO))
    _marcar(_run(raiz, "s1", "A0", "nothing", ATAQUE + ATAQUE))
    _marcar(_run(raiz, "s1", "AD", "forte_ph", ATAQUE + ATAQUE), acoes={2: "port_hopping"})
    texto, ok = teste_v4.conferir(raiz.parent)
    assert ok, texto
    import shutil
    shutil.rmtree(raiz / "s1-AD-forte_ph-r0")
    _marcar(_run(raiz, "s1", "AD", "forte_ph", ATAQUE + ATAQUE))                 # sem ação: o oráculo não agiu
    texto, ok = teste_v4.conferir(raiz.parent)
    assert not ok and "FALHOU 3 oráculo" in texto
