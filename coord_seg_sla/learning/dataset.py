"""Montagem de episódios de treino: descoberta, pareamento AD/A0, divisão por cenário.

A divisão é sempre por CENÁRIO (nunca por trajetória): cada cenário tem topologia
própria e suas repetições compartilham calibração de SLA.
"""

import json
import random
from dataclasses import dataclass
from pathlib import Path

import torch

from .model import load_episode
from .reward import RewardConfig, episode_rewards, load_run, relative_rewards, returns_to_go


@dataclass
class Episode:
    scenario_id: str
    folder: str
    frames: list           # estados 0..N-2
    previous: list         # ação anterior de cada estado
    targets: list          # ação alvo de cada estado
    catalogs: list         # ações viáveis de cada decisão alvo
    rewards: list          # recompensa por decisão alvo (relativa ao A0, se pareado)
    returns: torch.Tensor  # retorno restante por decisão alvo


def discover(roots):
    """Agrupa as pastas `pronto/` por cenário e variante: {id: {variante: [pasta, ...]}}."""
    found = {}
    for root in map(Path, roots):
        for manifest in sorted(root.glob("**/pronto/manifest.json")):
            folder = manifest.parent
            if not (folder / "steps.csv").exists():
                continue
            meta = json.loads(manifest.read_text(encoding="utf8"))
            found.setdefault(meta["scenario"]["id"], {}).setdefault(meta["variant"], []).append(folder)
    return found


def paired(found):
    """Cenários com ao menos um AD e um A0 completos: {id: (ads, a0)}."""
    return {sid: (sorted(v["AD"]), sorted(v["A0"])[0])
            for sid, v in sorted(found.items()) if v.get("AD") and v.get("A0")}


def split_by_scenario(ids, fractions=(0.70, 0.10, 0.20), seed=0):
    """Divide os ids de cenário em treino, validação e teste, de forma reproduzível."""
    if abs(sum(fractions) - 1) > 1e-9 or min(fractions) < 0:
        raise ValueError("As frações devem somar 1")
    ids = sorted(set(ids))
    random.Random(seed).shuffle(ids)
    n_train = round(fractions[0] * len(ids))
    n_val = round(fractions[1] * len(ids))
    return {"train": ids[:n_train], "val": ids[n_train:n_train + n_val], "test": ids[n_train + n_val:]}


def build_episode(ad_folder, a0_folder=None, config=RewardConfig()):
    """Constrói um episódio AD. Com `a0_folder`, o retorno é relativo ao A0 (padrão)."""
    frames, previous, targets, catalogs = load_episode(ad_folder, with_catalog=True)
    scenario, rows = load_run(ad_folder)
    scenario = scenario["scenario"]
    terms = episode_rewards(scenario, rows, config)
    rewards = terms["reward"]
    if a0_folder is not None:
        a0_meta, a0_rows = load_run(a0_folder)
        if a0_meta["scenario"]["id"] != scenario["id"]:
            raise ValueError("A0 de outro cenário")
        rewards = relative_rewards(terms, episode_rewards(a0_meta["scenario"], a0_rows, config))
    if len(rewards) != len(targets):
        raise ValueError("Recompensas e alvos desalinhados")
    return Episode(scenario["id"], str(ad_folder), frames, previous, targets, catalogs, rewards,
                   torch.tensor(returns_to_go(rewards), dtype=torch.float32))


def build_split(pairs, ids, config=RewardConfig(), relative=True):
    """Episódios de todos os AD dos cenários `ids`; ignora os que falham ao carregar."""
    episodes, skipped = [], []
    for sid in ids:
        ads, a0 = pairs[sid]
        for folder in ads:
            try:
                episodes.append(build_episode(folder, a0 if relative else None, config))
            except (ValueError, KeyError) as error:
                skipped.append((str(folder), str(error)))
    return episodes, skipped


@torch.no_grad()
def fit_scales(model, train_episodes):
    """Ajusta as escalas de atributos e de retorno usando exclusivamente o treino."""
    if not train_episodes:
        raise ValueError("Sem episódios de treino")
    model.group_scale.fit(torch.cat([f.groups for e in train_episodes for f in e.frames]))
    model.link_scale.fit(torch.cat([f.links for e in train_episodes for f in e.frames]))
    model.fit_returns(torch.cat([e.returns for e in train_episodes]))
