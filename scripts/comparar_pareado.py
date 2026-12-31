"""Comparação PAREADA das políticas, cenário a cenário, contra o mesmo A0.

O `eval_rollout` resume cada política por médias com IC largo (n=50) e uma média de ρ que é
frágil: ρ = 1 − H_AD/H_A0 não tem piso, e um cenário em que o A0 quase não sofreu dano
pode valer −3 sozinho. Aqui a pergunta é outra — COMO cada política se comporta e se uma é
melhor que a outra NOS MESMOS cenários:

1. Por política (por cenário; a mixture, com 3 reps, entra pela média das reps):
   - ρ robusto: mediana e média aparada (10%), % de cenários contidos (ρ>0) e piorados (ρ<−0,1);
   - decomposição do retorno relativo: ΔSLA (o que a defesa ganhou de SLA) e ΔOP (o custo de
     agir), já que retorno(λ_op) = ΔSLA − λ_op·ΔOP. Mostra se a diferença entre políticas vem
     de conter melhor ou só de agir menos;
   - comportamento: ações por episódio e os tipos de ação mais usados.
2. Confronto direto entre pares (mesmo cenário, mesmo A0): vitórias/empates/derrotas em ΔSLA
   e em dano, teste do sinal exato e IC bootstrap pareado da diferença média.
3. Recorte por estrato do cenário (tipo de ataque, família, tamanho, faixa de carga).

Com `--min-sinal X`, compara só os cenários em que o ataque é visível na medição: custo de SLA
do ataque = ΣSLA(00) − ΣSLA(A0) ≥ X (ex.: 0,56 = 2× o ruído de repetir o A0 medido pelo ruido.py).

Uso:
    PYTHONPATH="$PWD" python scripts/comparar_pareado.py ~/val_junto/book ~/val_junto/mint35 ~/val_junto/pc4
    PYTHONPATH="$PWD" python scripts/comparar_pareado.py ~/val_junto/* --min-sinal 0.56
    # opções: --base mixture (referência dos confrontos), --estratos attack_type family size band
"""
import argparse
import collections
import math
import random
import statistics
from pathlib import Path

from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run

EMPATE = 1e-9
CFG = RewardConfig(lam_op=0.15, rollback_bonus=0.05)


# ---------- métricas de um run (sobre os termos já calculados) ----------
def _harm(t):
    return sum(m + d for m, d in zip(t["c_mag"], t["c_dur"]))


def metricas_run(t_ad, t_a0, acoes):
    """Métricas de um run AD contra o seu A0. `acoes`: tipos de ação das decisões alvo."""
    h_ad, h_a0 = _harm(t_ad), _harm(t_a0)
    return {
        "dsla": sum(t_ad["sla"]) - sum(t_a0["sla"]),
        "dop": sum(t_ad["op"]) - sum(t_a0["op"]),
        "harm": h_ad,
        "harm_a0": h_a0,
        "rho": None if h_a0 <= 0 else 1.0 - h_ad / h_a0,
        "n_acoes": sum(a not in ("NOTHING", "rollback") for a in acoes),
        "tipos": collections.Counter(a for a in acoes if a != "NOTHING"),
    }


def por_cenario(runs):
    """Junta as reps de um cenário (média; tipos somados)."""
    out = {k: statistics.mean(r[k] for r in runs) for k in ("dsla", "dop", "harm", "harm_a0", "n_acoes")}
    rhos = [r["rho"] for r in runs if r["rho"] is not None]
    out["rho"] = statistics.mean(rhos) if rhos else None
    out["tipos"] = sum((r["tipos"] for r in runs), collections.Counter())
    return out


# ---------- estatística ----------
def media_aparada(vals, frac=0.10):
    s = sorted(vals)
    k = int(len(s) * frac)
    s = s[k:len(s) - k] or s
    return statistics.mean(s)


def p_sinal(vitorias, derrotas):
    """p bilateral exato do teste do sinal (empates descartados)."""
    n = vitorias + derrotas
    if n == 0:
        return 1.0
    k = min(vitorias, derrotas)
    cauda = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * cauda)


def ic_bootstrap(difs, reps=10000, seed=0):
    if not difs:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    n = len(difs)
    medias = sorted(sum(difs[rng.randrange(n)] for _ in range(n)) / n for _ in range(reps))
    return medias[int(0.025 * reps)], medias[int(0.975 * reps)]


def confronto(a, b, chave, maior_melhor=True):
    """a, b: {sid: métricas}. Compara nos cenários em comum."""
    comuns = sorted(set(a) & set(b))
    difs = [a[s][chave] - b[s][chave] for s in comuns]
    if not maior_melhor:
        difs = [-d for d in difs]
    v = sum(d > EMPATE for d in difs)
    d_ = sum(d < -EMPATE for d in difs)
    return {"n": len(comuns), "vitorias": v, "empates": len(difs) - v - d_, "derrotas": d_,
            "p": p_sinal(v, d_), "media": statistics.mean(difs) if difs else float("nan"),
            "ic": ic_bootstrap(difs)}


# ---------- leitura ----------
def _parse(nome):
    partes = nome.split("-")
    return tuple(partes) if len(partes) == 4 else None


def carregar(roots, cfg=CFG):
    """{política: {sid: métricas por cenário}}, {sid: strata}."""
    a0, ads, strata = {}, collections.defaultdict(lambda: collections.defaultdict(list)), {}
    for root in map(Path, roots):
        for pronto in sorted(root.glob("**/pronto")):
            info = _parse(pronto.parent.name)
            if not info:
                continue
            sid, variant, nome, _ = info
            if variant == "A0" and nome == "nothing":
                a0[sid] = pronto
            elif variant == "AD":
                ads[nome][sid].append(pronto)
    cache = {}

    def termos(pasta):
        if pasta not in cache:
            meta, rows = load_run(pasta)
            cache[pasta] = (meta, rows, episode_rewards(meta["scenario"], rows, cfg))
        return cache[pasta]

    politicas = {}
    for nome, por_sid in ads.items():
        politicas[nome] = {}
        for sid, pastas in por_sid.items():
            if sid not in a0:
                continue
            meta0, _, t_a0 = termos(a0[sid])
            strata[sid] = meta0["scenario"].get("strata", {})
            runs = []
            for p in pastas:
                _, rows, t_ad = termos(p)
                acoes = [r["action"]["action_type"].partition(":")[0] for r in rows[1:]]
                runs.append(metricas_run(t_ad, t_a0, acoes))
            politicas[nome][sid] = por_cenario(runs)
    return politicas, strata


def sinais_ataque(roots, cfg=CFG):
    """{sid: ΣSLA(00) − ΣSLA(A0)} — quanto o ataque, sem defesa, custa em SLA no cenário."""
    pares = collections.defaultdict(dict)
    for root in map(Path, roots):
        for pronto in sorted(root.glob("**/pronto")):
            info = _parse(pronto.parent.name)
            if info and info[2] == "nothing" and info[3] == "r0" and info[1] in ("00", "A0"):
                pares[info[0]][info[1]] = pronto
    out = {}
    for sid, p in pares.items():
        if "00" in p and "A0" in p:
            meta, rows_a0 = load_run(p["A0"])
            _, rows_00 = load_run(p["00"])
            cen = meta["scenario"]          # os limites calibrados valem para os dois
            out[sid] = (sum(episode_rewards(cen, rows_00, cfg)["sla"])
                        - sum(episode_rewards(cen, rows_a0, cfg)["sla"]))
    return out


# ---------- relatório ----------
def resumo(nome, cen):
    rhos = [m["rho"] for m in cen.values() if m["rho"] is not None]
    dsla = [m["dsla"] for m in cen.values()]
    dop = [m["dop"] for m in cen.values()]
    tipos = sum((m["tipos"] for m in cen.values()), collections.Counter())
    total = sum(tipos.values()) or 1
    print(f"=== [{nome}]  {len(cen)} cenários ===")
    if rhos:
        print(f"  ρ: mediana={statistics.median(rhos):+.3f}  média aparada={media_aparada(rhos):+.3f}  "
              f"(média simples={statistics.mean(rhos):+.3f}, min={min(rhos):+.2f})  n={len(rhos)}")
        print(f"     contidos (ρ>0): {sum(r > 0 for r in rhos)}/{len(rhos)}   "
              f"piorados (ρ<−0,1): {sum(r < -0.1 for r in rhos)}/{len(rhos)}")
    print(f"  ΔSLA (ganho de SLA vs A0): média={statistics.mean(dsla):+.3f}  mediana={statistics.median(dsla):+.3f}")
    print(f"  ΔOP  (custo de agir):      média={statistics.mean(dop):+.3f}   → retorno(λ)=ΔSLA−λ·ΔOP")
    print(f"  ações por episódio: média={statistics.mean(m['n_acoes'] for m in cen.values()):.1f}   "
          "tipos: " + (", ".join(f"{k} {v / total:.0%}" for k, v in tipos.most_common(5)) or "-"))
    print()


def imprimir_confronto(a, b, pa, pb):
    print(f"--- {a} × {b} (mesmos cenários) ---")
    for chave, rotulo, maior in (("dsla", "ΔSLA (maior é melhor)", True), ("harm", "dano (menor é melhor)", False)):
        c = confronto(pa, pb, chave, maior)
        print(f"  {rotulo:24s} {a} vence {c['vitorias']}, empata {c['empates']}, perde {c['derrotas']} "
              f"(n={c['n']}, teste do sinal p={c['p']:.3f})  vantagem média de {a}={c['media']:+.3f} "
              f"IC95%=[{c['ic'][0]:+.3f}, {c['ic'][1]:+.3f}]")
    print()


def imprimir_estratos(politicas, strata, chaves):
    for chave in chaves:
        grupos = collections.defaultdict(set)
        for sid, st in strata.items():
            if chave in st:
                grupos[st[chave]].add(sid)
        if not grupos:
            continue
        print(f"--- por {chave}: mediana de ρ (contidos/total) ---")
        nomes = sorted(politicas)
        print("  " + " " * 14 + "".join(f"{n:>20s}" for n in nomes))
        for valor in sorted(grupos, key=str):
            linha = f"  {str(valor)[:12]:12s} n={len(grupos[valor]):<2d}"
            for n in nomes:
                rhos = [politicas[n][s]["rho"] for s in grupos[valor]
                        if s in politicas[n] and politicas[n][s]["rho"] is not None]
                linha += (f"{statistics.median(rhos):+8.3f} ({sum(r > 0 for r in rhos)}/{len(rhos)})".rjust(20)
                          if rhos else "-".rjust(20))
            print(linha)
        print()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--base", default="mixture", help="referência dos confrontos (padrão: mixture)")
    ap.add_argument("--estratos", nargs="*", default=["attack_type", "family", "size", "band"])
    ap.add_argument("--min-sinal", type=float, default=None,
                    help="só cenários com custo de SLA do ataque (00 − A0) ≥ este valor")
    args = ap.parse_args()

    politicas, strata = carregar(args.roots)
    if not politicas:
        raise SystemExit("nenhum run AD pareado a um A0 encontrado")
    if args.min_sinal is not None:
        sinais = sinais_ataque(args.roots)
        vals = sorted(sinais.values())
        q = lambda f: vals[int(f * (len(vals) - 1))]
        print(f"custo de SLA do ataque (00 − A0) em {len(vals)} cenários: "
              f"p10={q(.1):+.3f} p25={q(.25):+.3f} mediana={q(.5):+.3f} p75={q(.75):+.3f} p90={q(.9):+.3f}")
        manter = {s for s, v in sinais.items() if v >= args.min_sinal}
        print(f"--min-sinal {args.min_sinal}: ficam {len(manter)} cenários (ataque visível na medição)\n")
        if not manter:
            raise SystemExit("nenhum cenário passa no filtro")
        politicas = {n: {s: m for s, m in c.items() if s in manter} for n, c in politicas.items()}
        strata = {s: v for s, v in strata.items() if s in manter}
    print(f"cenários com A0: {len(strata)} | políticas: "
          + ", ".join(f"{n} ({len(c)})" for n, c in sorted(politicas.items())) + "\n")
    for nome in sorted(politicas):
        resumo(nome, politicas[nome])
    outras = sorted(n for n in politicas if n != args.base)
    if args.base in politicas:
        for n in outras:
            imprimir_confronto(n, args.base, politicas[n], politicas[args.base])
    for i, a in enumerate(outras):
        for b in outras[i + 1:]:
            imprimir_confronto(a, b, politicas[a], politicas[b])
    imprimir_estratos(politicas, strata, args.estratos)


if __name__ == "__main__":
    main()
