"""Encoder espaço-temporal para aprender intervenções defensivas offline."""

import csv
import json
from pathlib import Path

import torch
from torch import nn

from .features import FeatureScale, GROUP_FIELDS, LINK_FIELDS, frame_from_record


from .actions import KINDS, action_indices, feasible_actions, undo_depths

csv.field_size_limit(10 ** 9)  # as linhas do steps.csv podem trazer JSON grande


def load_episode(folder, *, with_catalog=False):
    """Alinha a observação pós-ação da linha i com a decisão da linha i+1.

    A observação inicial, anterior à ação 0, não é gravada. A decisão 0 nunca
    é alvo de treino e a ação 0 é a ação anterior do primeiro frame.
    Com with_catalog=True, o quarto resultado contém as opções de cada alvo.
    """
    folder = Path(folder)
    meta = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    scenario = meta["scenario"]
    if meta["variant"] == "00" and "baselines" in scenario:
        raise ValueError("O SLA do controle 00 foi reanotado com janelas futuras do episódio")
    names = sorted(scenario["classes"])
    frames, actions, resources = [], [], []
    catalogs = []
    with (folder / "steps.csv").open(encoding="utf8", newline="") as stream:
        for i, row in enumerate(csv.DictReader(stream)):
            if int(row["step"]) != i or row["episode"] != scenario["id"]:
                raise ValueError("Trajetória descontínua ou cenário incompatível")
            actions.append(action_indices(json.loads(row["action"]), names))
            if with_catalog and meta.get("schema") == 3:
                entries = json.loads(row["valid_actions"])
                options = [action_indices({"action_type": f"{kind}:{dest}" if dest is not None else kind,
                                           "entity_index": src}, names)
                           for kind, src, dest in entries]
                if actions[-1] not in options:
                    raise ValueError("Ação fora do catálogo registrado")
                catalogs.append(options)
            state = json.loads(row["resources"])
            resources.append(state)
            frames.append(frame_from_record(scenario, {
                "resources": state, "observation": json.loads(row["observation"])
            }))
    if len(frames) < 2:
        raise ValueError("São necessárias duas janelas para alinhar estado e alvo")
    episode = frames[:-1], actions[:-1], actions[1:]
    if with_catalog:
        if catalogs:
            return (*episode, catalogs[1:])
        depths = undo_depths(actions)
        catalogs = [feasible_actions(state, scenario["reserve"], depth, names)
                    for state, depth in zip(resources[:-1], depths[1:])]
        return (*episode, catalogs)
    return episode


class GraphLayer(nn.Module):
    """Grafo bipartido completo entre grupos e enlaces, com matrizes distintas
    para rotas ativas e alternativas. Em cada classe de rota, agrega por média.
    Os sentidos enlace→grupo e grupo→enlace compartilham as duas matrizes e a LayerNorm.
    """

    def __init__(self, width):
        super().__init__()
        self.message = nn.ModuleList(nn.Linear(width, width) for _ in range(2))
        self.norm = nn.LayerNorm(width)

    def forward(self, groups, links, active):
        group_update = torch.zeros_like(groups)
        link_update = torch.zeros_like(links)
        for weights, project in zip((~active, active), self.message):
            w = weights.to(groups.dtype)
            group_update += w @ project(links) / w.sum(-1, keepdim=True).clamp(min=1)
            wt = w.transpose(-2, -1)
            link_update += wt @ project(groups) / wt.sum(-1, keepdim=True).clamp(min=1)
        return self.norm(groups + group_update.relu()), self.norm(links + link_update.relu())


class ManagementTransformer(nn.Module):
    """Uma trajetória por chamada mantém apenas entidades reais na atenção e na perda."""

    def __init__(self, width=48, heads=4, max_steps=128):
        super().__init__()
        self.group_scale = FeatureScale(GROUP_FIELDS)
        self.link_scale = FeatureScale(LINK_FIELDS)
        self.group_input = nn.Linear(2 * len(GROUP_FIELDS), width)
        self.link_input = nn.Linear(2 * len(LINK_FIELDS), width)
        self.entity_type = nn.Embedding(2, width)
        self.spatial = nn.ModuleList(GraphLayer(width) for _ in range(2))
        self.action = nn.Embedding(len(KINDS), width)
        self.role = nn.Embedding(3, width)
        self.token_type = nn.Embedding(3, width)
        self.register_buffer("return_scale", torch.tensor(1.0))
        self.rtg = nn.Linear(1, width)
        self.position = nn.Embedding(max_steps, width)
        layer = nn.TransformerEncoderLayer(width, heads, 2 * width, batch_first=True)
        self.temporal = nn.TransformerEncoder(layer, 2)
        self.policy = nn.Sequential(nn.Linear(4 * width, width), nn.GELU(), nn.Linear(width, 1))

    @torch.no_grad()
    def fit_returns(self, values):
        """Ajusta a escala dos retornos com o desvio populacional do treino."""
        values = torch.as_tensor(values).to(self.return_scale)
        if not values.numel() or not values.isfinite().all():
            raise ValueError("Retornos de treino vazios ou não finitos")
        self.return_scale.copy_(values.std(unbiased=False).clamp_min(1e-8))

    def forward(self, frames, previous_actions, returns=None):
        """R_t opcional é fornecido pelo chamador e alinhado à decisão alvo."""
        steps = len(frames)
        if not 0 < steps <= self.position.num_embeddings or len(previous_actions) != steps:
            raise ValueError("Histórico de ações e janelas incompatível")
        device = self.position.weight.device
        groups = torch.stack([f.groups for f in frames]).to(device)
        links = torch.stack([f.links for f in frames]).to(device)
        active = torch.stack([f.active_edges for f in frames]).to(device)
        groups = self.group_input(self.group_scale(groups)) + self.entity_type.weight[0]
        links = self.link_input(self.link_scale(links)) + self.entity_type.weight[1]
        for layer in self.spatial:
            groups, links = layer(groups, links, active)
        state = torch.cat((groups, links), dim=1)
        roles = torch.zeros(state.shape[:2], dtype=torch.long, device=device)
        for i, (_, src, dst) in enumerate(previous_actions):
            if src is not None:
                roles[i, src] = 1
            if dst is not None:
                roles[i, dst] = 2
        kinds = torch.tensor([a[0] for a in previous_actions], device=device)
        tokens = [self.action(kinds)[:, None] + self.role(roles) + self.token_type.weight[0]]
        if returns is not None:
            if returns.shape != (steps,):
                raise ValueError("Esperado um retorno por decisão")
            returns = returns.to(state)
            if not returns.isfinite().all():
                raise ValueError("Retornos não finitos")
            tokens.append(self.rtg((returns / self.return_scale)[:, None])[:, None].expand_as(state) + self.token_type.weight[1])
        tokens.append(state + self.token_type.weight[2])
        position = self.position(torch.arange(steps, device=device))
        sequence = torch.stack(tokens, dim=1) + position[:, None, None]
        sequence = sequence.flatten(0, 1).transpose(0, 1)
        mask = torch.ones(sequence.shape[1], sequence.shape[1], dtype=torch.bool, device=device).triu(1)
        encoded = self.temporal(sequence, mask=mask)[:, len(tokens)-1::len(tokens)].transpose(0, 1)
        groups, links = encoded.split((groups.shape[1], links.shape[1]), dim=1)
        for layer in self.spatial:
            groups, links = layer(groups, links, active)
        return torch.cat((groups, links), dim=1)

    def score_actions(self, entities, candidates):
        """Pontua apenas candidatos fornecidos para uma decisão, incluindo ações globais."""
        if not candidates:
            raise ValueError("Conjunto de ações viáveis vazio")
        context = entities.mean(0)
        zero = torch.zeros_like(context)
        rows = [torch.cat((context, self.action.weight[kind],
                           zero if src is None else entities[src],
                           zero if dst is None else entities[dst]))
                for kind, src, dst in candidates]
        return self.policy(torch.stack(rows)).squeeze(-1)

    def imitation_loss(self, embeddings, feasible_actions, targets):
        """Entropia cruzada por janela sobre as alternativas viáveis no instante da decisão."""
        if not len(targets) or len(embeddings) != len(targets) or len(feasible_actions) != len(targets):
            raise ValueError("É preciso um alvo e um conjunto de ações por janela")
        losses = []
        for entities, candidates, target in zip(embeddings, feasible_actions, targets):
            if len(set(candidates)) != len(candidates) or target not in candidates:
                raise ValueError("Catálogo duplicado ou intervenção observada fora do catálogo")
            logits = self.score_actions(entities, candidates)
            label = torch.tensor([candidates.index(target)], device=logits.device)
            losses.append(nn.functional.cross_entropy(logits[None], label))
        return torch.stack(losses).mean()
