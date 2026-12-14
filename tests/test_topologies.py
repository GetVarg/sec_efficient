from collections import Counter

from coord_seg_sla.experiments.topologies import (
    GROUPS_RANGE,
    HOST_LIMIT,
    HOSTS_RANGE,
    generate,
    write_bank,
)

CAMPOS = {"ip", "router_switch", "mac", "default_path_switch"}


def test_determinismo():
    assert generate(123) == generate(123)


def test_seeds_diferentes_mudam():
    assert generate(1) != generate(2)


def test_formato_e_limites():
    lo, hi = HOSTS_RANGE
    for seed in range(60):
        topo = generate(seed)
        grupos = Counter(h["default_path_switch"] for h in topo.values())
        assert GROUPS_RANGE[0] <= len(grupos) <= GROUPS_RANGE[1]
        assert 1 <= len(topo) <= HOST_LIMIT
        assert all(lo <= n <= hi for n in grupos.values())
        ips = [h["ip"] for h in topo.values()]
        macs = [h["mac"] for h in topo.values()]
        assert len(set(ips)) == len(ips)
        assert len(set(macs)) == len(macs)
        assert all(set(h) == CAMPOS for h in topo.values())


def test_rotulos_de_grupo_contiguos():
    grupos = sorted({h["default_path_switch"] for h in generate(7).values()})
    esperado = [f"s{101 + i}" for i in range(len(grupos))]
    assert grupos == esperado


def test_bank_sem_duplicatas(tmp_path):
    nomes = write_bank(tmp_path, 12, master_seed=7)
    assert len(nomes) == 12
    conteudos = {(tmp_path / n).read_text() for n in nomes}
    assert len(conteudos) == 12  # nenhum arquivo idêntico a outro
