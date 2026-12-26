"""Seleção de trajetórias acima do A0 (ciclo iterativo). Sem Mininet."""

import csv
import json

import pytest

from scripts.selecionar_acima_a0 import avaliar_par, coletar, selecionar

NAMES = ["a", "b"]
LIMIT = 0.1


def _scenario(sid, reserve=2):
    classes = {n: dict(tolerable_latency_s=LIMIT, tolerable_jitter_s=LIMIT, tolerable_loss=LIMIT,
                       sla_class="padrao") for n in NAMES}
    topology = {f"h{i}": dict(default_path_switch=NAMES[i % 2]) for i in range(4)}
    return dict(id=sid, classes=classes, topology=topology, reserve=reserve)


def _run(root, sid, variant, damage, actions, policy, rep=0):
    folder = root / f"{sid}-{variant}-{policy}-r{rep}" / "pronto"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps(
        dict(variant=variant, policy=policy, scenario=_scenario(sid))), encoding="utf8")
    with (folder / "steps.csv").open("w", newline="", encoding="utf8") as stream:
        writer = csv.DictWriter(stream, fieldnames=["step", "episode", "action", "observation", "resources"])
        writer.writeheader()
        for i, (d, kind) in enumerate(zip(damage, actions)):
            obs = dict(entity_type=["HOST_GROUP"] * 2 + ["LINK"] * 2, mask=[True] * 4,
                       kpi=[[0.1] * 29 for _ in range(4)], attack_detected=[0, 0],
                       sla=[[0, -d * LIMIT, 0.05, 0.05], [0, 0.05, 0.05, 0.05]])
            res = dict(replicas={n: 1 for n in NAMES},
                       paths={n: n for n in NAMES}, bandwidth_mbps={n: 10.0 for n in NAMES})
            action = dict(action_type=kind, entity_index=None if kind in ("NOTHING", "rollback") else 0)
            writer.writerow(dict(step=i, episode=sid, action=json.dumps(action),
                                 observation=json.dumps(obs), resources=json.dumps(res)))
    return folder


def _terms(reward, c_mag, c_dur):
    return {"reward": reward, "c_mag": c_mag, "c_dur": c_dur}


def test_avaliar_par_contencao_e_retorno():
    ad = _terms([0.0, 0.0], [0.1, 0.1], [0.0, 0.0])
    a0 = _terms([-0.2, -0.2], [0.5, 0.5], [1.0, 1.0])
    manter, score, rho, retorno = avaliar_par(ad, a0, criterio="contencao", limiar=0.0)
    assert manter and rho > 0 and retorno > 0 and score == rho
    manter_r, score_r, _, _ = avaliar_par(ad, a0, criterio="retorno", limiar=0.0)
    assert manter_r and score_r == retorno


def test_avaliar_par_descarta_pior_e_sem_dano():
    a0 = _terms([-0.2, -0.2], [0.5, 0.5], [1.0, 1.0])
    pior = _terms([-0.5, -0.5], [0.9, 0.9], [1.0, 1.0])            # AD pior que o A0
    assert not avaliar_par(pior, a0, criterio="contencao", limiar=0.0)[0]
    assert not avaliar_par(pior, a0, criterio="retorno", limiar=0.0)[0]
    sem_dano = _terms([0.0, 0.0], [0.0, 0.0], [0.0, 0.0])          # A0 sem dano: ρ indefinido
    manter, _, rho, _ = avaliar_par(a0, sem_dano, criterio="contencao", limiar=0.0)
    assert rho is None and not manter


def test_selecionar_empacota_so_os_acima_do_a0(tmp_path):
    origem = tmp_path / "runs"
    inc = tmp_path / "incremento"
    # mantém: AD contém o dano melhor que o A0
    _run(origem, "sk", "AD", [0, 3, 1, 0], ["NOTHING", "replica_increase", "NOTHING", "NOTHING"], "dt")
    _run(origem, "sk", "A0", [0, 3, 3, 3], ["NOTHING"] * 4, "nothing")
    # descarta: AD igual ao A0 (ρ = 0, não supera)
    _run(origem, "sd", "AD", [0, 3, 3, 3], ["NOTHING"] * 4, "dt")
    _run(origem, "sd", "A0", [0, 3, 3, 3], ["NOTHING"] * 4, "nothing")
    # descarta: A0 sem dano (ρ indefinido)
    _run(origem, "sz", "AD", [0, 1, 0, 0], ["NOTHING"] * 4, "dt")
    _run(origem, "sz", "A0", [0, 0, 0, 0], ["NOTHING"] * 4, "nothing")

    resumo = selecionar([origem], inc, nome="dt", criterio="contencao", limiar=0.0, log=lambda *_: None)

    assert resumo["mantidas"] == 1 and resumo["descartadas"] == 2 and resumo["cenarios_mantidos"] == 1
    assert (inc / "selecao.json").exists()
    # o incremento tem só o cenário mantido, com seu A0 pareado junto (sem torch)
    empacotado = coletar([inc], nome="dt")
    assert len(empacotado) == 1
    (info,) = empacotado.values()
    assert info["a0"] is not None and len(info["pol"]) == 1

    # e o loader de treino real o descobre e pareia (precisa de torch)
    pytest.importorskip("torch")
    from coord_seg_sla.learning.dataset import discover, paired
    pares = paired(discover([inc]))
    assert sorted(pares) == ["sk"] and len(pares["sk"]) == 1
