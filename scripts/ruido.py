"""Piso de ruído da medição: quanto o SLA muda SEM a defesa fazer nada.

Usa um experimento natural dos dados existentes: runs AD em que a política não agiu em
nenhuma janela (todas as ações = NOTHING) são, na prática, o A0 rodado de novo. Comparar
esses runs com o A0 do cenário mostra o ruído:

  * MESMA realização (rep 0 — o A0 também é rep 0, mesma semente de tráfego): sobra só o
    ruído da emulação (tempo, escalonamento do Mininet/OVS);
  * OUTRA realização (rep ≥ 1 — semente de tráfego diferente da do A0): ruído da emulação
    + variação do próprio tráfego. É o ruído embutido no retorno relativo das reps ≥ 1 do
    treino (o 00/A0 é coletado uma vez, e as reps AD 1..R são comparadas a ele).

Depois compara com os runs que AGIRAM (por nº de ações) e mede a dispersão entre as reps de
um mesmo cenário (mixture/ciclo). Se a dispersão "sem fazer nada" for da mesma ordem que a
dos runs que agiram, a diferença entre políticas — e a escolha da "melhor rep" — é sorte.

Uso:
    PYTHONPATH="$PWD" python scripts/ruido.py ~/val_junto/book ~/val_junto/mint35 ~/val_junto/pc4
    PYTHONPATH="$PWD" python scripts/ruido.py ~/ciclo_junto/book ~/ciclo_junto/mint35 ~/ciclo_junto/pc4
"""
import argparse
import collections
import statistics
from pathlib import Path

from coord_seg_sla.learning.reward import episode_rewards, load_run
from scripts.comparar_pareado import CFG, _parse, metricas_run, sinais_ataque


def carregar_runs(roots, cfg=CFG):
    """Uma entrada por run AD pareado: política, cenário, rep, nº de ações (≠ NOTHING), ΔSLA, ρ."""
    a0, ads = {}, []
    for root in map(Path, roots):
        for pronto in sorted(root.glob("**/pronto")):
            info = _parse(pronto.parent.name)
            if not info:
                continue
            sid, variant, nome, rep = info
            if variant == "A0" and nome == "nothing":
                a0[sid] = pronto
            elif variant == "AD":
                ads.append((nome, sid, int(rep.lstrip("r")), pronto))
    termos_a0, runs = {}, []
    for nome, sid, rep, pasta in ads:
        if sid not in a0:
            continue
        if sid not in termos_a0:
            meta, rows = load_run(a0[sid])
            termos_a0[sid] = episode_rewards(meta["scenario"], rows, cfg)
        meta, rows = load_run(pasta)
        acoes = [r["action"]["action_type"].partition(":")[0] for r in rows[1:]]
        m = metricas_run(episode_rewards(meta["scenario"], rows, cfg), termos_a0[sid], acoes)
        m.update(politica=nome, sid=sid, rep=rep, n_qualquer=sum(a != "NOTHING" for a in acoes))
        runs.append(m)
    return runs


def quantis(vals):
    s = sorted(vals)
    q = lambda p: s[min(len(s) - 1, int(round(p * (len(s) - 1))))]
    return q(0.05), q(0.25), q(0.5), q(0.75), q(0.95)


def linha(rotulo, runs):
    if not runs:
        print(f"  {rotulo:38s} n=0")
        return None
    d = [r["dsla"] for r in runs]
    rhos = [r["rho"] for r in runs if r["rho"] is not None]
    p5, p25, p50, p75, p95 = quantis(d)
    dp = statistics.pstdev(d)
    absr = sorted(abs(x) for x in rhos)
    rho_txt = (f" | |ρ| mediano={statistics.median(absr):.3f} p90={absr[int(0.9 * (len(absr) - 1))]:.3f}"
               if absr else "")
    print(f"  {rotulo:38s} n={len(d):<4d} ΔSLA dp={dp:.3f}  p5..p95=[{p5:+.3f}, {p95:+.3f}]  "
          f"mediana={p50:+.3f}{rho_txt}")
    return dp


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--min-sinal", type=float, default=None,
                    help="só cenários com custo de SLA do ataque (00 − A0) ≥ este valor")
    args = ap.parse_args()
    runs = carregar_runs(args.roots)
    if not runs:
        raise SystemExit("nenhum run AD pareado a um A0")
    if args.min_sinal is not None:
        manter = {s for s, v in sinais_ataque(args.roots).items() if v >= args.min_sinal}
        runs = [r for r in runs if r["sid"] in manter]
        print(f"--min-sinal {args.min_sinal}: {len(manter)} cenários")
        parados0 = [r for r in runs if r["n_qualquer"] == 0 and r["rep"] == 0]
        if parados0:
            d = sorted(r["dsla"] for r in parados0)
            print(f"  runs SEM AÇÃO nesses cenários (= A0 de novo): n={len(d)}  ΔSLA mediana={statistics.median(d):+.3f}  "
                  f"média={statistics.mean(d):+.3f}  — se for > 0, o filtro sozinho já faz 'parecer' contenção "
                  f"(regressão à média)")
            por_pol = collections.defaultdict(list)
            for r in runs:
                if r["n_qualquer"] > 0:
                    por_pol[r["politica"]].append(r["dsla"])
            for pol, v in sorted(por_pol.items()):
                print(f"  runs COM ação [{pol}]: n={len(v)}  ΔSLA mediana={statistics.median(v):+.3f}  média={statistics.mean(v):+.3f}")
        print()
    print(f"{len(runs)} runs AD pareados | políticas: "
          + ", ".join(f"{k} ({v})" for k, v in sorted(collections.Counter(r['politica'] for r in runs).items())))
    print("ΔSLA = ganho de SLA do run em relação ao A0 do cenário (0 = igual ao A0)\n")

    parados = [r for r in runs if r["n_qualquer"] == 0]
    print("1) PISO DE RUÍDO — runs sem NENHUMA ação (= o A0 rodado de novo):")
    piso_mesma = linha("mesma realização do A0 (rep 0)", [r for r in parados if r["rep"] == 0])
    piso_outra = linha("outra realização (rep ≥ 1)", [r for r in parados if r["rep"] >= 1])

    print("\n2) RUNS QUE AGIRAM, por nº de ações (todas as reps):")
    agiram = [r for r in runs if r["n_qualquer"] > 0]
    dp_agiram = linha("qualquer nº de ações", agiram)
    for rot, lo, hi in (("1 ação", 1, 1), ("2–3 ações", 2, 3), ("4–6 ações", 4, 6), ("7+ ações", 7, 10 ** 9)):
        linha(rot, [r for r in agiram if lo <= r["n_qualquer"] <= hi])

    print("\n3) DISPERSÃO ENTRE REPS DO MESMO CENÁRIO (mesma política):")
    grupos = collections.defaultdict(list)
    for r in runs:
        grupos[(r["politica"], r["sid"])].append(r["dsla"])
    for pol in sorted({p for p, _ in grupos}):
        dps = [statistics.pstdev(v) for (p, _), v in grupos.items() if p == pol and len(v) >= 2]
        if dps:
            print(f"  {pol:38s} {len(dps)} cenários com ≥2 reps: dp mediano entre reps={statistics.median(dps):.3f}")

    print("\n4) LEITURA:")
    ref = piso_mesma if piso_mesma is not None else piso_outra
    if ref is not None and dp_agiram:
        razao = ref / dp_agiram
        print(f"  ruído sem ação (dp={ref:.3f}) / dispersão dos runs que agiram (dp={dp_agiram:.3f}) = {razao:.2f}")
        if razao >= 0.7:
            print("  → o ruído é da mesma ordem do efeito: diferenças entre políticas e a 'melhor rep' são, em boa parte, sorte.")
        elif razao >= 0.35:
            print("  → o ruído é uma fração grande do efeito: comparar políticas exige várias reps por cenário.")
        else:
            print("  → o ruído é pequeno perto do efeito: as ações mudam o SLA; o limite não é a medição.")
    else:
        print("  sem runs parados suficientes para medir o piso de ruído")


if __name__ == "__main__":
    main()
