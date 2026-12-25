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


def _pair_key(meta):
    return (meta["scenario"]["id"], meta.get("repetition", 0),
            json.dumps(meta["scenario"].get("classes"), sort_keys=True))


def _cal_key(meta):
    return (meta["scenario"]["id"],
            json.dumps(meta["scenario"].get("classes"), sort_keys=True))


def paired(found):
    """Pares AD/A0 por cenário. Cada repetição AD é pareada ao A0 da MESMA
    calibração (mesmo cenário e classes). Como há um único A0 por cenário, as 3
    repetições AD entram no treino; o par da mesma repetição é usado quando existe."""
    out = {}
    for sid, variants in found.items():
        controls = {}
        controls_cal = {}
        for folder in sorted(variants.get("A0", [])):
            meta = json.loads((folder / "manifest.json").read_text())
            controls.setdefault(_pair_key(meta), folder)
            controls_cal.setdefault(_cal_key(meta), folder)
        for ad in sorted(variants.get("AD", [])):
            meta = json.loads((ad / "manifest.json").read_text())
            a0 = controls.get(_pair_key(meta)) or controls_cal.get(_cal_key(meta))
            if a0 is not None:
                out.setdefault(sid, []).append((ad, a0))
    return out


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
    ad_meta, rows = load_run(ad_folder)
    scenario = ad_meta["scenario"]
    terms = episode_rewards(scenario, rows, config)
    rewards = terms["reward"]
    if a0_folder is not None:
        a0_meta, a0_rows = load_run(a0_folder)
        if _cal_key(a0_meta) != _cal_key(ad_meta):
            raise ValueError("A0 de outro cenário ou calibração")
        rewards = relative_rewards(terms, episode_rewards(a0_meta["scenario"], a0_rows, config))
    if len(rewards) != len(targets):
        raise ValueError("Recompensas e alvos desalinhados")
    return Episode(scenario["id"], str(ad_folder), frames, previous, targets, catalogs, rewards,
                   torch.tensor(returns_to_go(rewards), dtype=torch.float32))


def build_split(pairs, ids, config=RewardConfig(), relative=True):
    """Episódios de todos os AD dos cenários `ids`; ignora os que falham ao carregar."""
    episodes, skipped = [], []
    for sid in ids:
        for folder, a0 in pairs[sid]:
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
