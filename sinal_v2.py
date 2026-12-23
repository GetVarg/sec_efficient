"""Indicadores de sinal para DT vs BC, comparando um ou mais datasets (v1 e v2).

Responde: os novos dados têm o que o DT precisa para ganhar do BC?
Para cada dataset (root) roda tres etapas, usando o modulo de recompensa do repo
(reward.py) sobre os arquivos crus — funciona em v1 e v2, sem torch nem GPU:

  Etapa 1  rho (a defesa contem dano?): distribuicao de rho = 1 - SH_AD/SH_A0.
  Etapa 2  dano por acao (a acao muda o resultado?): dano medio por tipo de acao em AD.
  Etapa 3  mini-BC vs mini-DT (o retorno preve a acao?): acuracia de um classificador
           raso prevendo a acao a partir do estado (mini-BC) vs estado+retorno (mini-DT).
           Se o mini-DT ganha do mini-BC, o retorno carrega sinal que o DT pode explorar.

Uso:   python sinal_v2.py runs_v2 runs        (lado a lado: v2 e depois v1)
       python sinal_v2.py runs_v2             (so um)
So depende de numpy alem do proprio pacote.
"""

import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

from coord_seg_sla.learning.reward import (RewardConfig, containment, episode_rewards,
                                           load_run, returns_to_go)

CFG = RewardConfig()
SEVERE = -5.0   # margem "ruim" para medicao ausente, ao montar features


def mapa_de_runs(root):
    """id do cenario -> {variante: pasta pronto}."""
    runs = defaultdict(dict)
    for manifest in Path(root).glob("**/pronto/manifest.json"):
        try:
            meta = json.loads(manifest.read_text(encoding="utf8"))
        except Exception:
            continue
        runs[meta["scenario"]["id"]][meta.get("variant")] = manifest.parent
    return runs


def agregados_sla(observation):
    """6 numeros: media e pior (min) margem de latencia, jitter e perda entre os grupos."""
    linhas = observation.get("sla") or []
    cols = [[], [], []]
    for linha in linhas:
        margens = linha[1:4]
        for k in range(3):
            v = margens[k] if k < len(margens) else None
            cols[k].append(SEVERE if v is None or (isinstance(v, float) and math.isnan(v)) else float(v))
    out = []
    for c in cols:
        out += [float(np.mean(c)), float(np.min(c))] if c else [0.0, 0.0]
    return out


def features_estado(scenario, row, kinds_idx):
    st = scenario.get("strata", {})
    prev = row["action"]["action_type"].partition(":")[0]
    return agregados_sla(row["observation"]) + [
        float(st.get("iota", 0) or 0), float(st.get("n_groups", 0) or 0),
        float(st.get("n_hosts", 0) or 0), float(kinds_idx.setdefault(prev, len(kinds_idx))),
    ]


def coleta(root):
    runs = mapa_de_runs(root)
    rhos, pares = [], 0
    dano_por_acao = defaultdict(list)
    kinds_idx = {}
    X, rtg, y = [], [], []
    for sid, vmap in runs.items():
        if "AD" not in vmap or "A0" not in vmap:
            continue
        try:
            meta_ad, rows_ad = load_run(vmap["AD"])
            meta_a0, rows_a0 = load_run(vmap["A0"])
            if len(rows_ad) < 2 or len(rows_ad) != len(rows_a0):
                continue
            t_ad = episode_rewards(meta_ad["scenario"], rows_ad, CFG)
            t_a0 = episode_rewards(meta_a0["scenario"], rows_a0, CFG)
        except Exception:
            continue
        pares += 1
        rho = containment(t_ad, t_a0)
        if rho is not None:
            rhos.append(rho)
        rel_rtg = returns_to_go([a - b for a, b in zip(t_ad["reward"], t_a0["reward"])])
        sc = meta_ad["scenario"]
        for i in range(1, len(rows_ad)):
            kind = rows_ad[i]["action"]["action_type"].partition(":")[0]
            dano_por_acao[kind].append(t_ad["c_mag"][i - 1] + t_ad["c_dur"][i - 1])
            X.append(features_estado(sc, rows_ad[i - 1], kinds_idx))
            rtg.append(rel_rtg[i - 1])
            y.append(kind)
    return dict(root=root, pares=pares, rhos=rhos, dano_por_acao=dano_por_acao,
                X=np.array(X, float), rtg=np.array(rtg, float), y=y)


def softmax_fit_acc(X, y, seed=0, iters=400, lr=0.5, l2=1e-3):
    """Regressao softmax simples (numpy); devolve acuracia num holdout de 30%."""
    rng = np.random.default_rng(seed)
    classes = sorted(set(y))
    if len(classes) < 2:
        return None  # uma classe so: previsao trivial, sem comparacao util
    idx = {c: k for k, c in enumerate(classes)}
    yv = np.array([idx[v] for v in y])
    mu, sd = X.mean(0), X.std(0)
    sd[sd < 1e-8] = 1.0
    Xn = np.hstack([(X - mu) / sd, np.ones((len(X), 1))])
    order = rng.permutation(len(Xn))
    corte = max(1, int(0.7 * len(Xn)))
    tr, te = order[:corte], order[corte:]
    if len(te) == 0:
        te = tr
    W = np.zeros((Xn.shape[1], len(classes)))
    Ytr = np.eye(len(classes))[yv[tr]]
    for _ in range(iters):
        logits = Xn[tr] @ W
        logits -= logits.max(1, keepdims=True)
        P = np.exp(logits)
        P /= P.sum(1, keepdims=True)
        grad = Xn[tr].T @ (P - Ytr) / len(tr) + l2 * W
        W -= lr * grad
    pred = (Xn[te] @ W).argmax(1)
    return float((pred == yv[te]).mean())


def relatorio(d):
    print(f"\n{'='*64}\nDATASET: {d['root']}   (pares AD/A0 usados: {d['pares']})")
    rhos = d["rhos"]
    print("\n[Etapa 1] rho = 1 - dano_AD/dano_A0  (a defesa contem dano?)")
    if rhos:
        a = np.array(rhos)
        print(f"  n={len(a)}  media={a.mean():+.3f}  desvio={a.std():.3f}  "
              f"min={a.min():+.3f}  max={a.max():+.3f}")
        print(f"  fracao rho>0.10 (defesa ajuda): {np.mean(a > 0.10):.2f}   "
              f"rho<=0 (nao ajuda/piora): {np.mean(a <= 0):.2f}")
        print("  LEITURA: sinal bom = fracao rho>0.10 alta E desvio nao-minusculo (rho varia).")
    else:
        print("  sem pares com dano em A0 (nada a conter).")
    print("\n[Etapa 2] dano medio por acao em AD  (a acao muda o resultado?)")
    for kind, vals in sorted(d["dano_por_acao"].items(), key=lambda kv: -len(kv[1])):
        print(f"  {kind:12} n={len(vals):5d}  dano_medio={np.mean(vals):.3f}")
    print("  LEITURA: sinal bom = acoes ativas com dano menor que 'NOTHING' (gap claro).")
    print("\n[Etapa 3] mini-BC vs mini-DT  (o retorno preve a acao?)")
    X, rtg, y = d["X"], d["rtg"], d["y"]
    if len(X) < 20 or len(set(y)) < 2:
        print(f"  decisoes insuficientes ou uma unica acao (n={len(X)}, classes={len(set(y))}).")
        return
    base = max(np.mean([v == c for v in y]) for c in set(y))
    bc = softmax_fit_acc(X, y)
    dt = softmax_fit_acc(np.hstack([X, rtg[:, None]]), y)
    print(f"  n_decisoes={len(X)}  classes={len(set(y))}  baseline(maioria)={base:.3f}")
    print(f"  mini-BC (estado)          acc={bc:.3f}")
    print(f"  mini-DT (estado+retorno)  acc={dt:.3f}   ganho={dt-bc:+.3f}")
    print("  LEITURA: ganho claramente >0 = o retorno carrega sinal que o DT pode explorar.")
    print("           ganho ~0 = retorno nao informa a acao; DT tende a empatar com BC (como no v1).")


def main():
    roots = sys.argv[1:]
    if not roots:
        print("uso: python sinal_v2.py <root1> [root2 ...]   (ex.: python sinal_v2.py runs_v2 runs)")
        return 1
    for root in roots:
        relatorio(coleta(root))
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
