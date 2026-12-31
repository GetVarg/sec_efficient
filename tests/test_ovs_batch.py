"""Comparação de redes do teste do ovs_batch (sem Mininet)."""
from scripts.testar_ovs_batch import NUMEROS_VOLATEIS, diferencas


def test_ignora_contadores_e_acusa_diferenca_real():
    l1 = "cookie=0x0, duration=1.5s, table=0, n_packets=3, n_bytes=180, priority=90,ip actions=output:2"
    l2 = "cookie=0x0, duration=9.1s, table=0, n_packets=0, n_bytes=0, priority=90,ip actions=output:2"
    assert NUMEROS_VOLATEIS.sub("", l1) == NUMEROS_VOLATEIS.sub("", l2)
    a = {"s1": dict(portas=["p1"], regras=["x"]), "tc:i": ["q"]}
    assert diferencas(a, dict(a)) == []
    assert diferencas(a, {"s1": dict(portas=["p1", "p2"], regras=["x"]), "tc:i": ["q"]}) == ["s1"]
