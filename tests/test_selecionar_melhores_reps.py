"""Seleção das melhores repetições (descarta a pior da trinca). Sem Mininet."""

import csv
import json

from scripts.selecionar_melhores_reps import coletar, ranquear, selecionar
from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run

NAMES = ["a", "b"]
LIMIT = 0.1


def _scenario(sid, reserve=2):
    classes = {n: dict(tolerable_latency_s=LIMIT, tolerable_jitter_s=LIMIT, tolerable_loss=LIMIT,
                       sla_class="padrao") for n in NAMES}
    topology = {f"h{i}": dict(default_path_switch=NAMES[i % 2]) for i in range(4)}
    return dict(id=sid, classes=classes, topology=topology, reserve=reserve)


def _run(root, sid, variant, damage, policy, rep=0):
    folder = root / f"{sid}-{variant}-{policy}-r{rep}" / "pronto"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps(
        dict(variant=variant, policy=policy, scenario=_scenario(sid))), encoding="utf8")
    with (folder / "steps.csv").open("w", newline="", encoding="utf8") as stream:
        writer = csv.DictWriter(stream, fieldnames=["step", "episode", "action", "observation", "resources"])
        writer.writeheader()
        for i, d in enumerate(damage):
            obs = dict(entity_type=["HOST_GROUP"] * 2 + ["LINK"] * 2, mask=[True] * 4,
                       kpi=[[0.1] * 29 for _ in range(4)], attack_detected=[0, 0],
                       sla=[[0, -d * LIMIT, 0.05, 0.05], [0, 0.05, 0.05, 0.05]])
            res = dict(replicas={n: 1 for n in NAMES},
                       paths={n: n for n in NAMES}, bandwidth_mbps={n: 10.0 for n in NAMES})
            action = dict(action_type="NOTHING", entity_index=None)
            writer.writerow(dict(step=i, episode=sid, action=json.dumps(action),
                                 observation=json.dumps(obs), resources=json.dumps(res)))
    return folder


def test_ranquear_ordena_melhor_para_pior(tmp_path):
    a0 = _run(tmp_path, "s", "A0", [0, 3, 3, 3], "nothing")
    bom = _run(tmp_path, "s", "AD", [0, 1, 1, 1], "mixture", rep=0)
    ruim = _run(tmp_path, "s", "AD", [0, 3, 3, 3], "mixture", rep=1)
    cfg = RewardConfig(lam_op=0.0, rollback_bonus=0.0)
    _, a0_rows = load_run(a0)
    a0_terms = episode_rewards(_scenario("s"), a0_rows, cfg)
    ranque = ranquear([ruim, bom], a0_terms, _scenario("s"), cfg)
    assert [p[1] for p in ranque] == [bom, ruim]      # melhor (menos dano) primeiro
    assert ranque[0][0] > ranque[1][0]


def test_descarta_a_pior_da_trinca(tmp_path):
    origem, saida = tmp_path / "runs", tmp_path / "treino"
    # trinca: r0 melhor, r1 médio, r2 = A0 (pior); A0 com dano pesado
    _run(origem, "trio", "A0", [0, 3, 3, 3], "nothing")
    _run(origem, "trio", "AD", [0, 1, 1, 1], "mixture", rep=0)
    _run(origem, "trio", "AD", [0, 2, 2, 2], "mixture", rep=1)
    _run(origem, "trio", "AD", [0, 3, 3, 3], "mixture", rep=2)
    # cenário com uma rep só: não há o que descartar
    _run(origem, "solo", "A0", [0, 2, 2, 2], "nothing")
    _run(origem, "solo", "AD", [0, 1, 1, 1], "mixture", rep=0)

    resumo = selecionar([origem], saida, descartar=1, log=lambda *_: None)

    assert resumo["cenarios"] == 2
    assert resumo["mantidas"] == 3 and resumo["descartadas"] == 1
    # a descartada é a pior rep do trio (r2, empatada com o A0 -> pior retorno)
    (desc,) = resumo["detalhe"]["descartadas"]
    assert desc["cenario"] == "trio" and desc["run"].endswith("-r2")

    # a raiz de treino tem: trio com 2 AD + A0; solo com 1 AD + A0
    empac = coletar([saida])
    por_sid = {cal[0]: info for cal, info in empac.items()}
    assert len(por_sid["trio"]["ad"]) == 2 and por_sid["trio"]["a0"] is not None
    assert len(por_sid["solo"]["ad"]) == 1 and por_sid["solo"]["a0"] is not None
