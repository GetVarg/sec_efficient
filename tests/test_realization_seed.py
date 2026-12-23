"""Seed de realização: varia o início/timing do ataque entre repetições sem mudar rede/potência."""

from random import Random

from coord_seg_sla.experiments.scenarios import jitter_phases


def test_jitter_phases_preserva_soma_e_duracao_do_ataque():
    phases, sec = [5.0, 10.0, 5.0], 2.5
    out = jitter_phases(phases, sec, Random(1))
    assert abs(sum(out) - sum(phases)) < 1e-9     # duração total constante
    assert out[1] == phases[1]                    # 'durante' (duração do ataque) intacta
    assert out[0] >= 0 and out[2] >= 0            # fases não-negativas
    assert jitter_phases(phases, sec, Random(1)) == out        # determinístico pela seed
    assert jitter_phases(phases, sec, Random(2)) != out        # varia entre repetições


def test_jitter_phases_sem_folga_nao_mexe():
    assert jitter_phases([0.0, 10.0, 5.0], 2.5, Random(1)) == [0.0, 10.0, 5.0]  # antes=0 -> span=0
