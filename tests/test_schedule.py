from coord_seg_sla.experiments.scenarios import bank
from scripts.schedule import estimate_mb, host_count, mem_total_mb


def test_estimate_cresce_com_hosts():
    assert estimate_mb(75, 500, 18, 200) > estimate_mb(30, 500, 18, 200)
    assert estimate_mb(0, 500, 18, 0) == 500


def test_mem_total_positivo():
    assert mem_total_mb() > 0


def test_host_count_bate_com_topologia():
    cenario = next(iter(bank()))
    assert 1 <= host_count(cenario) <= 99
