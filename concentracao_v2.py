"""Teste da hipotese do ingresso unico + diagnostico por politica (v2 da analise).

Corrige a versao anterior: pareia AD/A0 por (id + repeticao) e NAO mistura as
politicas num bolo so. Agora um cenario com runs rules_a, rules_b e random gera
tres comparacoes AD/A0 (uma por politica), em vez de descartar as outras.

Roda sobre os dados coletados (pastas pronto/), reaproveitando o modulo de
recompensa do repo (reward.py) e a geometria de caminhos (topologies_v2).
So depende de numpy alem do proprio pacote.

  Etapa A  rho por POLITICA (rules_a/rules_b/random): a defesa contem dano?
  Etapa B  C_trend medio por acao, por politica: QUAL acao baixa o dano.
  Etapa C  concentracao topologica (precisa de network no manifesto): rho por
           grau de fuga do cenario, e o teste decisivo re-rota sem/ com fuga.
  Etapa D  sanidade do port_hopping: ele realmente troca o caminho gravado em
           resources['paths']? C_trend quando troca vs quando nao troca.

Uso:   python concentracao_v2.py runs_v2 [outro_root ...]
       python concentracao_v2.py --autoteste
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

from coord_seg_sla.learning.reward import (RewardConfig, containment,
                                           episode_rewards, load_run)
from coord_seg_sla.experiments.topologies_v2 import path_links

CFG = RewardConfig()

REROTA = {"port_hopping", "redirect"}
ESCALA = {"replica_increase", "replica_expand", "replica_decrease",
          "replica_shrink", "bw_increase", "bw_decrease"}


def familia(kind):
    if kind in REROTA:
        return "rerota"
    if kind in ESCALA:
        return "escala"
    return "passiva"


def indexar(root):
    """(id, repeticao) -> dict com 'A0' (pasta) e 'AD' (lista de (policy, pasta))."""
    idx = defaultdict(lambda: {"A0": None, "AD": []})
    for manifest in Path(root).glob("**/pronto/manifest.json"):
        try:
            meta = json.loads(manifest.read_text(encoding="utf8"))
        except Exception:
            continue
        sid = meta["scenario"]["id"]
        rep = meta.get("repetition", 0)
        variant = meta.get("variant")
        slot = idx[(sid, rep)]
        if variant == "A0":
            slot["A0"] = manifest.parent
        elif variant == "AD":
            slot["AD"].append((meta.get("policy", "?"), manifest.parent))
    return idx


def grupos_escapaveis(network):
    """grupo -> relevante (atacante acerta o caminho padrao E existe rota limpa)."""
    attacker = network["attacker"]["paths"]
    out = {}
    for g, info in network["groups"].items():
        if g not in attacker:
            continue
        atk = set(path_links(attacker[g]))
        cand = info["paths"]
        acerta = bool(set(path_links(cand[0])) & atk)
        fuga = any(not (set(path_links(c)) & atk) for c in cand)
        out[g] = acerta and fuga
    return out


def coleta(root):
    idx = indexar(root)
    pares = []                                  # um registro por (cenario, politica)
    trend = defaultdict(lambda: defaultdict(list))   # policy -> kind -> [C_trend]
    hop = dict(trocou=[], manteve=[])           # C_trend do port_hopping por efeito
    sem_network = 0
    for (sid, rep), slot in idx.items():
        if slot["A0"] is None or not slot["AD"]:
            continue
        try:
            meta_a0, rows_a0 = load_run(slot["A0"])
            t_a0 = episode_rewards(meta_a0["scenario"], rows_a0, CFG)
        except Exception:
            continue
        for policy, pasta_ad in slot["AD"]:
            try:
                meta_ad, rows_ad = load_run(pasta_ad)
                if len(rows_ad) < 2 or len(rows_ad) != len(rows_a0):
                    continue
                t_ad = episode_rewards(meta_ad["scenario"], rows_ad, CFG)
            except Exception:
                continue
            rho = containment(t_ad, t_a0)
            sc = meta_ad["scenario"]
            names = sorted(sc["classes"])
            familias = set()
            for i in range(1, len(rows_ad)):
                act = rows_ad[i]["action"]
                kind = act["action_type"].partition(":")[0]
                if familia(kind) != "passiva":
                    familias.add(familia(kind))
                trend[policy][kind].append(t_ad["trend"][i - 1])
                # sanidade do port_hopping: o caminho do grupo mudou?
                if kind == "port_hopping" and act["entity_index"] is not None:
                    ent = act["entity_index"]
                    if ent < len(names):
                        g = names[ent]
                        antes = rows_ad[i - 1]["resources"]["paths"].get(g)
                        depois = rows_ad[i]["resources"]["paths"].get(g)
                        chave = "trocou" if antes != depois else "manteve"
                        hop[chave].append(t_ad["trend"][i - 1])
            perfil = ("usou re-rota" if "rerota" in familias
                      else "so escala" if "escala" in familias else "passivo")
            net = sc.get("network")
            if net is None:
                sem_network += 1
                frac = None
            else:
                esc = grupos_escapaveis(net)
                frac = float(np.mean(list(esc.values()))) if esc else 0.0
            pares.append(dict(policy=policy, rho=rho, perfil=perfil, frac_escap=frac))
    return dict(root=root, pares=pares, trend=trend, hop=hop, sem_network=sem_network)


def _resumo(registros):
    r = np.array([x["rho"] for x in registros if x["rho"] is not None], float)
    if len(r) == 0:
        return "n=0 (sem dano em A0)"
    return (f"n={len(r):4d}  rho_medio={r.mean():+.3f}  mediana={np.median(r):+.3f}  "
            f"desvio={r.std():.3f}  frac(rho>0.10)={np.mean(r > 0.10):.2f}")


def relatorio(d):
    pares = d["pares"]
    print(f"\n{'=' * 72}\nDATASET: {d['root']}   (comparacoes AD/A0: {len(pares)})")
    politicas = sorted({p["policy"] for p in pares})

    print("\n[Etapa A] rho por politica  (a defesa contem dano?)")
    print(f"  {'TODAS':12}  {_resumo(pares)}")
    for pol in politicas:
        print(f"  {pol:12}  {_resumo([p for p in pares if p['policy'] == pol])}")
    print("  LEITURA: mediana > 0 e frac(rho>0.10) alta = a politica contem. desvio")
    print("           enorme = resultado instavel (ajuda tanto quanto atrapalha).")

    print("\n[Etapa B] C_trend medio por acao e politica  (+ = baixou C_mag na janela)")
    for pol in politicas:
        print(f"  --- {pol} ---")
        linhas = [(familia(k), k, len(v), float(np.mean(v)))
                  for k, v in d["trend"][pol].items()]
        for fam, k, n, m in sorted(linhas, key=lambda x: (x[0], -x[2])):
            print(f"    [{fam:7}] {k:17} n={n:5d}  C_trend={m:+.4f}")

    print("\n[Etapa C] concentracao topologica  (fuga = fracao de grupos com rota limpa)")
    com_net = [p for p in pares if p["frac_escap"] is not None]
    if not com_net:
        print("  PULADA: manifestos sem 'network'.")
    else:
        def balde(f):
            return "sem fuga" if f <= 0 else "fuga total" if f >= 0.999 else "fuga parcial"
        for nome in ("sem fuga", "fuga parcial", "fuga total"):
            print(f"  {nome:13}  {_resumo([p for p in com_net if balde(p['frac_escap']) == nome])}")
        rr = [p for p in com_net if p["perfil"] == "usou re-rota"]
        print("  >> teste decisivo: re-rota em 'sem fuga' vs 'fuga total'")
        print(f"     sem fuga    {_resumo([p for p in rr if balde(p['frac_escap']) == 'sem fuga'])}")
        print(f"     fuga total  {_resumo([p for p in rr if balde(p['frac_escap']) == 'fuga total'])}")

    print("\n[Etapa D] sanidade do port_hopping  (o caminho gravado realmente muda?)")
    tr, mn = d["hop"]["trocou"], d["hop"]["manteve"]
    tot = len(tr) + len(mn)
    if tot == 0:
        print("  nenhuma decisao de port_hopping com entidade identificada.")
    else:
        print(f"  decisoes port_hopping: {tot}   trocou caminho: {len(tr)} "
              f"({len(tr)/tot:.2f})   manteve: {len(mn)} ({len(mn)/tot:.2f})")
        if tr:
            print(f"    C_trend quando TROCOU   media={np.mean(tr):+.4f}")
        if mn:
            print(f"    C_trend quando MANTEVE  media={np.mean(mn):+.4f}")
        print("  LEITURA: se 'manteve' domina, o port_hopping e quase no-op (os caminhos")
        print("           candidatos se repetem / nao ha pra onde ir) -- nao e bug, e a rede.")


def autoteste():
    net = {"groups": {"g1": {"paths": [["a1", "c0", "e0"], ["a1", "c1", "e0"]]},
                      "g2": {"paths": [["a2", "c0", "e0"], ["a2", "c0", "e0"]]}},
           "attacker": {"paths": {"g1": ["k", "a1", "c0", "e0"], "g2": ["k", "c0", "e0"]}}}
    esc = grupos_escapaveis(net)
    assert esc["g1"] and not esc["g2"], esc
    assert path_links(["a1", "c0", "e0"]) == ["a1-c0", "c0-e0"]
    print("autoteste OK: g1 escapavel, g2 nao.")
    return 0


def main():
    args = sys.argv[1:]
    if not args:
        print("uso: python concentracao_v2.py <root1> [root2 ...]   |   --autoteste")
        return 1
    if args[0] == "--autoteste":
        return autoteste()
    for root in args:
        relatorio(coleta(root))
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
