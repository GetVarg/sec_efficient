import csv
import json

import pytest

torch = pytest.importorskip("torch")
from coord_seg_sla.learning.dataset import (build_episode, build_split, discover, fit_scales, paired,
                                            split_by_scenario)
from coord_seg_sla.learning.model import ManagementTransformer
from coord_seg_sla.learning.reward import (RewardConfig, containment, episode_rewards, group_damage,
                                           load_run, relative_rewards, returns_to_go)
from coord_seg_sla.learning.train import evaluate, train

NAMES = ["a", "b"]
LIMIT = 0.1


def scenario(sid, reserve=2):
    classes = {n: dict(tolerable_latency_s=LIMIT, tolerable_jitter_s=LIMIT, tolerable_loss=LIMIT,
                       sla_class="padrao") for n in NAMES}
    topology = {f"h{i}": dict(default_path_switch=NAMES[i % 2]) for i in range(4)}
    return dict(id=sid, classes=classes, topology=topology, reserve=reserve)


def write_run(root, sid, variant, damage, actions, replicas=None):
    """`damage[i]` = excesso relativo de latência (x-L)/L do grupo a na janela i; b fica no limite."""
    folder = root / f"{sid}-{variant}-x-r0" / "pronto"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps(
        dict(variant=variant, scenario=scenario(sid))), encoding="utf8")
    with (folder / "steps.csv").open("w", newline="", encoding="utf8") as stream:
        writer = csv.DictWriter(stream, fieldnames=["step", "episode", "action", "observation", "resources"])
        writer.writeheader()
        for i, (d, kind) in enumerate(zip(damage, actions)):
            obs = dict(entity_type=["HOST_GROUP"] * 2 + ["LINK"] * 2, mask=[True] * 4,
                       kpi=[[0.1] * 29 for _ in range(4)], attack_detected=[0, 0],
                       sla=[[0, -d * LIMIT, 0.05, 0.05], [0, 0.05, 0.05, 0.05]])
            res = dict(replicas={n: (replicas[i] if replicas else 1) if n == "a" else 1 for n in NAMES},
                       paths={n: n for n in NAMES}, bandwidth_mbps={n: 10.0 for n in NAMES})
            action = dict(action_type=kind, entity_index=None if kind in ("NOTHING", "rollback") else 0)
            writer.writerow(dict(step=i, episode=sid, action=json.dumps(action),
                                 observation=json.dumps(obs), resources=json.dumps(res)))
    return folder


def test_group_damage():
    limits = [0.1, 0.1, 0.1]
    assert group_damage([0.0, 0.0, 0.0], limits) == 0.0
    assert group_damage([-0.1, 0.05, 0.05], limits) == pytest.approx(0.5 * 0.5 + 0.5 * 0.5 / 3)
    # latência ausente = 2,0 s (v = 19); jitter ausente não viola
    expected = 19 / 20
    assert group_damage([None, 0.05, 0.05], limits) == pytest.approx(0.5 * expected + 0.5 * expected / 3)
    assert group_damage([0.0, None, None], limits) == 0.0
    assert group_damage([-1.0, 0.0, 0.0], [0.0, 0.1, 0.1]) < 1.0  # limite zero não divide por zero


def test_reward_terms_and_rollback(tmp_path):
    kinds = ["port_hopping", "replica_increase", "NOTHING", "rollback", "rollback"]
    # janelas: 0, piora (2), piora (3), melhora (0), 0
    folder = write_run(tmp_path, "s1", "AD", [0, 2, 3, 0, 0], kinds, replicas=[1, 2, 2, 1, 1])
    meta, rows = load_run(folder)
    config = RewardConfig(lam_op=0.15, rollback_bonus=0.05)
    out = episode_rewards(meta["scenario"], rows, config)
    assert len(out["reward"]) == 4
    # decisão 1: replica_increase paga C_act = 1 e C_rep = 1/2 da fração (a: 1 de 2 grupos, 1 de 2 réplicas extras)
    assert out["c_act"] == [1.0, 0.0, 0.0, 0.0]
    assert out["bonus"] == [0.0, 0.0, 0.05, 0.0]  # só o 1º rollback vem após uma piora
    assert out["c_dur"][0] == 0.5 and out["c_dur"][3] == 0.0
    expected = (-0.4 * out["c_mag"][0] - 0.5 * out["c_dur"][0] + 0.1 * out["trend"][0]
                - 0.15 * (0.5 * out["c_rep"][0] + 0.5 * 1.0))
    assert out["reward"][0] == pytest.approx(expected)
    assert out["trend"][0] < 0 < out["trend"][2]


def test_bonus_cap():
    with pytest.raises(ValueError):
        RewardConfig(lam_op=0.15, rollback_bonus=0.2)


def test_returns_and_relative(tmp_path):
    assert returns_to_go([1.0, 2.0, 3.0]) == [6.0, 5.0, 3.0]
    ad = write_run(tmp_path, "s1", "AD", [0, 3, 1, 0], ["NOTHING", "replica_increase", "NOTHING", "NOTHING"])
    a0 = write_run(tmp_path, "s1", "A0", [0, 3, 3, 3], ["NOTHING"] * 4)
    (m1, r1), (m0, r0) = load_run(ad), load_run(a0)
    t_ad, t_a0 = (episode_rewards(m1["scenario"], r1), episode_rewards(m0["scenario"], r0))
    assert relative_rewards(t_a0, t_a0) == [0.0, 0.0, 0.0]
    assert sum(relative_rewards(t_ad, t_a0)) > 0  # a defesa reduziu o dano
    assert 0 < containment(t_ad, t_a0) < 1
    assert containment(t_a0, t_a0) == 0.0


def test_split_by_scenario():
    ids = [f"s{i}" for i in range(100)]
    split = split_by_scenario(ids, seed=3)
    assert split == split_by_scenario(ids[::-1], seed=3)
    assert [len(split[k]) for k in ("train", "val", "test")] == [70, 10, 20]
    assert not (set(split["train"]) & set(split["val"]) or set(split["val"]) & set(split["test"])
                or set(split["train"]) & set(split["test"]))
    assert sorted(sum(split.values(), [])) == sorted(ids)


@pytest.fixture
def runs(tmp_path):
    for k in range(6):
        write_run(tmp_path, f"s{k}", "AD", [0, 2, 1, 0, 0, 0],
                  ["NOTHING", "replica_increase", "NOTHING", "port_hopping", "NOTHING", "NOTHING"])
        write_run(tmp_path, f"s{k}", "A0", [0, 2, 2, 2, 2, 2], ["NOTHING"] * 6)
    write_run(tmp_path, "solo", "AD", [0, 1, 0], ["NOTHING"] * 3)  # sem A0: não pareia
    return tmp_path


def test_discover_pairing_and_episode(runs):
    pairs = paired(discover([runs]))
    assert sorted(pairs) == [f"s{k}" for k in range(6)]
    ad, a0 = pairs["s0"][0]
    episode = build_episode(ad, a0)
    assert len(episode.frames) == len(episode.targets) == len(episode.catalogs) == 5
    assert len(episode.returns) == 5 and episode.targets[-1] == episode.catalogs[-1][0]
    absolute = build_episode(ad)
    assert not torch.allclose(absolute.returns, episode.returns)


@pytest.mark.parametrize("conditioned", [False, True])
def test_training_loop_overfits_small_set(runs, conditioned):
    pairs = paired(discover([runs]))
    train_eps, skipped = build_split(pairs, sorted(pairs)[:4])
    val_eps, _ = build_split(pairs, sorted(pairs)[4:])
    assert not skipped
    torch.manual_seed(0)
    model = ManagementTransformer(width=16, heads=2)
    with pytest.raises(RuntimeError):
        train(model, train_eps, conditioned=conditioned, epochs=1)  # escalas sem ajuste
    fit_scales(model, train_eps)
    history = train(model, train_eps, val_eps, conditioned=conditioned, epochs=12, lr=3e-3,
                    batch_size=2, patience=20, log=lambda *_: None)
    assert history[-1]["train_loss"] < history[0]["train_loss"]
    assert all(torch.isfinite(torch.tensor(h["val_loss"])) for h in history)
    metrics = evaluate(model, val_eps, conditioned)
    assert 0 <= metrics["top1"] <= 1


def test_pareamento_exige_mesma_calibracao(runs):
    """00 regerado: A0 com `classes` diferente (e que ordena primeiro) não pode parear com o AD."""
    import shutil
    src = runs / "s1-A0-x-r0"
    copy = runs / "0copia" / "s1-A0-x-r0"
    shutil.copytree(src, copy.parent / copy.name)
    manifest = copy / "pronto" / "manifest.json"
    meta = json.loads(manifest.read_text())
    meta["scenario"]["classes"]["a"]["tolerable_latency_s"] = 0.5
    manifest.write_text(json.dumps(meta))
    pairs = paired(discover([runs]))
    _, a0 = pairs["s1"][0]
    assert "0copia" not in str(a0) and json.loads((a0 / "manifest.json").read_text()) == json.loads(
        (src / "pronto" / "manifest.json").read_text())
    # se só existir o A0 com calibração diferente, o cenário sai do pareamento
    shutil.rmtree(src)
    assert "s1" not in paired(discover([runs]))


def test_repetitions_use_their_own_control(runs):
    import shutil
    for variant in ("AD", "A0"):
        source = runs / f"s0-{variant}-x-r0"
        for rep in (1, 2):
            copy = runs / f"s0-{variant}-x-r{rep}"
            shutil.copytree(source, copy)
            manifest = copy / "pronto" / "manifest.json"
            meta = json.loads(manifest.read_text())
            meta["repetition"] = rep
            manifest.write_text(json.dumps(meta))
    pairs = paired(discover([runs]))
    assert len(pairs["s0"]) == 3
    for ad, a0 in pairs["s0"]:
        assert ad.parent.name[-2:] == a0.parent.name[-2:]
    episodes, skipped = build_split(pairs, ["s0"])
    assert len(episodes) == 3 and not skipped


# --- Extração v2: topologia geral multi-enlace -------------------------------

def _mini_scenario_v2():
    classes = {"g1": {"sla_class": "padrao", "tolerable_latency_s": 0.3,
                      "tolerable_jitter_s": 0.02, "tolerable_loss": 0.02},
               "g2": {"sla_class": "critico", "tolerable_latency_s": 0.2,
                      "tolerable_jitter_s": 0.01, "tolerable_loss": 0.005}}
    net = {"links": [{"name": "a-c", "a": "a", "b": "c", "bw": 10.0},
                     {"name": "c-e", "a": "c", "b": "e", "bw": 10.0},
                     {"name": "a2-c", "a": "a2", "b": "c", "bw": 5.0}],
           "groups": {"g1": {"paths": [["a", "c", "e"]]},
                      "g2": {"paths": [["a2", "c", "e"]]}}}
    topo = {f"h{i}": {"default_path_switch": ("g1" if i < 3 else "g2")} for i in range(5)}
    return {"schema": 2, "classes": classes, "network": net, "topology": topo, "reserve": 2}


def _mini_obs_v2():
    return {"entity_type": ["HOST_GROUP", "HOST_GROUP", "LINK", "LINK", "LINK"],
            "mask": [True] * 5, "kpi": [[0.1] * 29 for _ in range(5)],
            "sla": [[0, 0.05, 0.05, 0.05] for _ in range(5)],
            "attack_detected": [0] * 5, "sla_percentiles": {}}


def test_frame_v2_bipartido_multi_enlace():
    """O frame v2 monta grupos (42), enlaces (7) e a máscara de rota ativa correta."""
    from coord_seg_sla.learning.features import frame_from_record
    res = {"paths": {"g1": 0, "g2": 0},
           "bandwidth_mbps": {"a-c": 10.0, "c-e": 10.0, "a2-c": 5.0},
           "replicas": {"g1": 1, "g2": 1}}
    fr = frame_from_record(_mini_scenario_v2(),
                           {"observation": _mini_obs_v2(), "resources": res})
    assert tuple(fr.groups.shape) == (2, 42)
    assert tuple(fr.links.shape) == (3, 7)
    assert tuple(fr.active_edges.shape) == (2, 3)
    # g1 roteia por a-c(0) e c-e(1); g2 por a2-c(2) e c-e(1)
    assert fr.active_edges[0].tolist() == [True, True, False]
    assert fr.active_edges[1].tolist() == [False, True, True]


def test_action_indices_fiel_ao_dado():
    """redirect numérico = índice de rota (como gravado); src passa direto; nome = v1."""
    from coord_seg_sla.learning.actions import action_indices, KINDS
    names = ["g1", "g2"]
    assert action_indices({"entity_index": 0, "action_type": "redirect:1"}, names) \
        == (KINDS.index("redirect"), 0, 1)
    assert action_indices({"entity_index": 9, "action_type": "bw_decrease"}, names) \
        == (KINDS.index("bw_decrease"), 9, None)
    assert action_indices({"entity_index": 0, "action_type": "redirect:g2"}, names) \
        == (KINDS.index("redirect"), 0, len(names) + 1)


def test_decision_engine_escolhe_acao_valida():
    """DTPolicy monta o frame, pontua o catálogo e escolhe uma ação viável."""
    import torch
    from coord_seg_sla.core.types import Action
    from coord_seg_sla.learning.features import frame_from_record
    from coord_seg_sla.learning.model import ManagementTransformer
    from coord_seg_sla.learning.decision_engine import DTPolicy
    scenario = _mini_scenario_v2()
    obs = _mini_obs_v2()
    res = {"paths": {"g1": 0, "g2": 0},
           "bandwidth_mbps": {"a-c": 10.0, "c-e": 10.0, "a2-c": 5.0},
           "replicas": {"g1": 1, "g2": 1}}
    frame = frame_from_record(scenario, {"observation": obs, "resources": res})
    model = ManagementTransformer()
    model.group_scale.fit(frame.groups)
    model.link_scale.fit(frame.links)
    model.fit_returns(torch.zeros(4))
    pol = DTPolicy(model, scenario, target_return=0.0)
    options = [Action(None, "NOTHING"), Action(0, "port_hopping"), Action(0, "redirect:1")]
    chosen = pol.choose(obs, res, options)
    assert chosen in options


def test_decision_engine_epsilon_explora_sem_modelo():
    """epsilon=1.0: escolha aleatória (nem toca o modelo) e reprodutível pela seed."""
    from coord_seg_sla.core.types import Action
    from coord_seg_sla.learning.decision_engine import DTPolicy
    scenario = _mini_scenario_v2()
    obs = _mini_obs_v2()
    res = {"paths": {"g1": 0, "g2": 0},
           "bandwidth_mbps": {"a-c": 10.0, "c-e": 10.0, "a2-c": 5.0},
           "replicas": {"g1": 1, "g2": 1}}
    options = [Action(None, "NOTHING"), Action(0, "port_hopping"), Action(0, "redirect:1")]
    # model=None: se explorar de fato, nunca chama o modelo; mesma seed -> mesma escolha
    a = DTPolicy(None, scenario, epsilon=1.0, seed=7).choose(obs, res, options)
    b = DTPolicy(None, scenario, epsilon=1.0, seed=7).choose(obs, res, options)
    assert a in options and a is b


def test_train_offline_split_v3_val_de_treino(runs, tmp_path, monkeypatch):
    """Com --val-de-treino, a validação de parada sai do treino e a val/teste do split ficam de fora."""
    import sys
    from scripts import train_offline
    split = tmp_path / "split.json"
    split.write_text(json.dumps(dict(train=[f"s{k}" for k in range(5)], val=["s5"], test=["solo"], semente=1)))
    out = tmp_path / "modelo"
    monkeypatch.setattr(sys, "argv", ["x", str(runs), "--split", str(split), "--val-de-treino", "0.2",
                                      "--epochs", "1", "--output", str(out), "--device", "cpu"])
    train_offline.main()
    usado = json.loads((out / "split.json").read_text())
    assert len(usado["val"]) == 1 and len(usado["train"]) == 4
    assert "s5" not in usado["train"] + usado["val"] and "solo" not in usado["train"] + usado["val"]
    rtg = json.loads((out / "rtg.json").read_text())
    assert rtg["p50"] <= rtg["p90"] <= rtg["max"] and rtg["n_episodios"] == 4
    assert (out / "model.pt").exists()
