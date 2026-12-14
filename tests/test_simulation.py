from collections import Counter

from scripts.run_simulation import MIX, pick_policy


def test_mix_soma_um():
    assert abs(sum(MIX.values()) - 1.0) < 1e-9


def test_determinismo():
    assert pick_policy(123) == pick_policy(123)


def test_politicas_validas():
    assert {pick_policy(s) for s in range(200)} <= set(MIX)


def test_distribuicao_cobre_o_mix():
    contagem = Counter(pick_policy(s) for s in range(600))
    # todas as políticas do mix aparecem e a aleatória é a mais frequente
    assert set(contagem) == set(MIX)
    assert contagem["random"] == max(contagem.values())
