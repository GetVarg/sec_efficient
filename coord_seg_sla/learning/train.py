"""Laço de treino offline: clonagem comportamental (sem retorno) e Decision Transformer (com retorno).

A entropia cruzada mede apenas a fidelidade à política de coleta. A qualidade deve
ser acompanhada por retorno relativo ao A0 e ρ na validação (avaliação em ambiente).
"""

import copy
import random

import torch


def _returns(episode, conditioned):
    return episode.returns if conditioned else None


def episode_loss(model, episode, conditioned):
    embeddings = model(episode.frames, episode.previous, _returns(episode, conditioned))
    return model.imitation_loss(embeddings, episode.catalogs, episode.targets)


@torch.no_grad()
def evaluate(model, episodes, conditioned):
    """Perda média e acurácia top-1 sobre o catálogo viável, com retornos reais da validação."""
    model.eval()
    losses, hits, total = [], 0, 0
    for episode in episodes:
        embeddings = model(episode.frames, episode.previous, _returns(episode, conditioned))
        losses.append(model.imitation_loss(embeddings, episode.catalogs, episode.targets).item())
        for entities, candidates, target in zip(embeddings, episode.catalogs, episode.targets):
            best = model.score_actions(entities, candidates).argmax().item()
            hits += candidates[best] == target
            total += 1
    return {"loss": sum(losses) / max(len(losses), 1), "top1": hits / max(total, 1)}


def train(model, train_episodes, val_episodes=(), *, conditioned, epochs=2, lr=1e-3,
          batch_size=8, patience=None, seed=0, log=print):
    """Treina in-place. Com `patience`, restaura os pesos de melhor perda de validação.

    Retorna o histórico por época. As escalas devem ter sido ajustadas antes (fit_scales).
    """
    if not train_episodes:
        raise ValueError("Sem episódios de treino")
    rng = random.Random(seed)
    torch.manual_seed(seed)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    history, best, best_state, stale = [], float("inf"), None, 0
    order = list(range(len(train_episodes)))
    for epoch in range(1, epochs + 1):
        model.train()
        rng.shuffle(order)
        total = 0.0
        for start in range(0, len(order), batch_size):
            batch = order[start:start + batch_size]
            optimizer.zero_grad()
            loss = torch.stack([episode_loss(model, train_episodes[i], conditioned) for i in batch]).mean()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            total += loss.item() * len(batch)
        entry = {"epoch": epoch, "train_loss": total / len(order)}
        if val_episodes:
            entry.update({f"val_{k}": v for k, v in evaluate(model, val_episodes, conditioned).items()})
        history.append(entry)
        log(" ".join(f"{k}={v:.4f}" if isinstance(v, float) else f"{k}={v}" for k, v in entry.items()))
        if val_episodes and patience is not None:
            if entry["val_loss"] < best - 1e-6:
                best, best_state, stale = entry["val_loss"], copy.deepcopy(model.state_dict()), 0
            else:
                stale += 1
                if stale >= patience:
                    break
    if best_state is not None:
        model.load_state_dict(best_state)
    return history
