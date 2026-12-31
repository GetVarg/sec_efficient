"""Comparação de redes do teste do ovs_batch (sem Mininet)."""
from scripts.testar_ovs_batch import NUMEROS_VOLATEIS, diferencas


def test_ignora_contadores_e_acusa_diferenca_real():
    l1 = "cookie=0x0, duration=1.5s, table=0, n_packets=3, n_bytes=180, priority=90,ip actions=output:2"
    l2 = "cookie=0x0, duration=9.1s, table=0, n_packets=0, n_bytes=0, priority=90,ip actions=output:2"
    assert NUMEROS_VOLATEIS.sub("", l1) == NUMEROS_VOLATEIS.sub("", l2)
    a = {"s1": dict(portas=["p1"], regras=["x"]), "tc:i": ["q"]}
    assert diferencas(a, dict(a)) == []
    assert diferencas(a, {"s1": dict(portas=["p1", "p2"], regras=["x"]), "tc:i": ["q"]}) == ["s1"]


def test_main_escolhe_grande_medio_pequeno_e_compara(monkeypatch, capsys):
    import scripts.testar_ovs_batch as t
    vistos = []

    def montar(cen, batch):
        vistos.append((len(cen["topology"]), batch))
        return {"s1": dict(portas=[], regras=["r"])}, {"total": 10.0 if not batch else 6.0, "montagem_net_start": 1.0}

    monkeypatch.setattr(t, "montar", montar)
    t.main(["--cenarios", "3"])
    out = capsys.readouterr().out
    tamanhos = [h for h, b in vistos if not b]
    assert tamanhos == sorted(tamanhos, reverse=True) and len(vistos) == 6
    assert "IDÊNTICA" in out and "pode ligar" in out
