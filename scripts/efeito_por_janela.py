"""Em que janela do episódio a defesa faz diferença? Só diagnóstico (só conta, sem simulação).

Para cada janela t do episódio (nos cenários de treino), compara o termo de SLA do run com defesa (AD)
com o do A0 do mesmo cenário, d_t = SLA_t(AD) − SLA_t(A0), contra o ruído da MESMA janela medido nos
gêmeos (A0 rodado de novo, mesma semente), e_t = SLA_t(A0') − SLA_t(A0):

  ruído      dp de e_t (gêmeos)
  dp AD−A0   dp de d_t
  excesso    √(dp(d)² − dp(e)²): a parte da diferença que NÃO é ruído (ações + estado); 0 se não sobra nada
  média      média de d_t, com IC 95%: > 0 a defesa ajudou nesta janela, < 0 atrapalhou
  agiu       fração dos AD que já tinham feito alguma ação até esta janela (ação ≠ NOTHING)
  agiu/não   média de d_t entre os que já tinham agido e entre os que ainda não (confundido: as regras
             da mixture agem quando o estado está ruim; é pista, não causa)

A ação registrada na linha t foi decidida depois de ver a janela t−1 e tem efeito medido na janela t.
A 1ª janela da fase 'durante' é medida antes que a defesa tenha visto o ataque.
Sem --reps, mostra três tabelas: todas as reps, só a rep 0 (mesma semente de tráfego do A0, como os
gêmeos) e só as reps 1–2 (semente diferente). A diferença entre elas é o peso da semente.

Uso (na BOOK):
    PYTHONPATH="$PWD" .venv/bin/python scripts/efeito_por_janela.py --runs runs_v3 ~/espelho_v3/mint35/runs_v3 \\
        ~/espelho_v3/pc4/runs_v3 --gemeos runs_v3_gemeos ~/espelho_v3/mint35/runs_v3_gemeos \\
        ~/espelho_v3/pc4/runs_v3_gemeos --split configs/split_v3.json
"""
import argparse
import collections
import json
import math
import re
import statistics
from pathlib import Path

from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run

RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r(?P<rep>\d+)$")
CFG = RewardConfig(lam_op=0.15, rollback_bonus=0.05)


def ler(pronto):
    """(termos de SLA por janela, fases, ações) das linhas 1..N−1."""
    meta, rows = load_run(pronto)
    t = episode_rewards(meta["scenario"], rows, CFG)
    fases = [(r.get("resources") or {}).get("phase") or "?" for r in rows[1:]]
    acoes = [r["action"]["action_type"].partition(":")[0] for r in rows[1:]]
    return t["sla"], fases, acoes


def carregar(raizes, manter=None):
    out = collections.defaultdict(dict)
    for raiz in map(Path, raizes):
        for pronto in raiz.glob("w*/*/pronto"):
            m = RUN.match(pronto.parent.name)
            if not m or (manter is not None and m["sid"] not in manter):
                continue
            if (pronto / "manifest.json").exists() and (pronto / "steps.csv").exists():
                out[m["sid"]][(m["variant"], int(m["rep"]))] = ler(pronto)
    return out


def _ic(v):
    if len(v) < 2:
        return float("nan"), float("nan")
    m, e = statistics.mean(v), 1.96 * statistics.stdev(v) / math.sqrt(len(v))
    return m - e, m + e


def tabela(runs, gemeos, reps=None):
    """`reps`: repetições do AD a usar (None = todas). Só a rep 0 tem a mesma semente de tráfego do A0
    (collector: realization = derive_seed(seed, repetição)); as outras somam a diferença de semente,
    que os gêmeos (mesma semente) não medem."""
    n_jan = max((len(j[0]) for rs in runs.values() for j in rs.values()), default=0)
    por = [dict(ruido=[], d=[], agiu=[], d_agiu=[], d_nao=[], fase=collections.Counter()) for _ in range(n_jan)]
    for sid, rs in runs.items():
        if ("A0", 0) not in rs:
            continue
        a0 = rs[("A0", 0)][0]
        if sid in gemeos and ("A0", 0) in gemeos[sid]:
            for t, (x, y) in enumerate(zip(gemeos[sid][("A0", 0)][0], a0)):
                por[t]["ruido"].append(x - y)
        for (v, rep), (termos, fases, acoes) in rs.items():
            if v != "AD" or (reps is not None and rep not in reps):
                continue
            ja = False
            for t, (x, y) in enumerate(zip(termos, a0)):
                ja = ja or acoes[t] not in ("NOTHING", "rollback")
                p = por[t]
                p["d"].append(x - y)
                p["agiu"].append(ja)
                (p["d_agiu"] if ja else p["d_nao"]).append(x - y)
                p["fase"][fases[t]] += 1
    L = ["janela fase      ruído  dp AD−A0  excesso    média AD−A0 [IC 95%]     agiu   média se agiu / se não"]
    resumo = []
    for t, p in enumerate(por):
        if not p["d"]:
            continue
        r = statistics.pstdev(p["ruido"]) if len(p["ruido"]) > 1 else float("nan")
        dp = statistics.pstdev(p["d"])
        exc = math.sqrt(max(0.0, dp ** 2 - r ** 2)) if r == r else float("nan")
        m, (lo, hi) = statistics.mean(p["d"]), _ic(p["d"])
        fase = p["fase"].most_common(1)[0][0]
        ma = statistics.mean(p["d_agiu"]) if p["d_agiu"] else float("nan")
        mn = statistics.mean(p["d_nao"]) if p["d_nao"] else float("nan")
        L.append(f"  {t + 1:>2}   {fase:<8} {r:>6.3f}   {dp:>6.3f}   {exc:>6.3f}    {m:+.3f} [{lo:+.3f}, {hi:+.3f}]"
                 f"   {sum(p['agiu']) / len(p['agiu']):>5.0%}   {ma:+.3f} / {mn:+.3f}")
        resumo.append((t + 1, fase, exc, m, lo, hi))
    if resumo:
        L.append("")
        exc_total = sum(e ** 2 for _, _, e, *_ in resumo if e == e) or 1.0
        for fase in ("antes", "durante", "depois"):
            parte = sum(e ** 2 for _, f, e, *_ in resumo if f == fase and e == e)
            L.append(f"   parte do excesso (o que não é ruído) na fase {fase:<8} {parte / exc_total:>5.0%}")
        sig = [(t, f, m) for t, f, _, m, lo, hi in resumo if lo > 0 or hi < 0]
        L.append("   janelas com média de AD−A0 diferente de zero (IC 95%): "
                 + (", ".join(f"{t} ({f}, {m:+.3f})" for t, f, m in sig) if sig else "nenhuma"))
    return "\n".join(L)


def por_duracao(runs, gemeos, rep=0):
    """Efeito do episódio (ΣSLA AD − ΣSLA A0, mesma semente) por nº de janelas de ataque do cenário,
    contra o ruído do episódio medido nos gêmeos. Com 1 janela, a defesa reativa não alcança o ataque;
    o que sobrar ali é efeito de ação tomada antes do ataque ou na recuperação depois dele."""
    ruido = [sum(gemeos[s][("A0", 0)][0]) - sum(rs[("A0", 0)][0]) for s, rs in runs.items()
             if s in gemeos and ("A0", 0) in gemeos[s] and ("A0", 0) in rs]
    r = statistics.pstdev(ruido) if len(ruido) > 1 else float("nan")
    grupos = collections.defaultdict(list)
    for s, rs in runs.items():
        if ("A0", 0) not in rs or ("AD", rep) not in rs:
            continue
        n = rs[("A0", 0)][1].count("durante")
        grupos[n].append(sum(rs[("AD", rep)][0]) - sum(rs[("A0", 0)][0]))
    L = [f"ruído do episódio (gêmeos, {len(ruido)}): dp {r:.3f}",
         "janelas de ataque   cenários   média AD−A0 [IC 95%]      dp AD−A0   excesso sobre o ruído"]
    for n in sorted(grupos):
        v = grupos[n]
        m, (lo, hi) = statistics.mean(v), _ic(v)
        dp = statistics.pstdev(v)
        exc = math.sqrt(max(0.0, dp ** 2 - r ** 2)) if r == r else float("nan")
        L.append(f"        {n}             {len(v):>4}     {m:+.3f} [{lo:+.3f}, {hi:+.3f}]     {dp:.3f}      {exc:.3f}")
    L.append("excesso = quanto o resultado do AD varia além do ruído (ações + estado); ~0 = as ações não mudam nada")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--gemeos", nargs="+", required=True)
    ap.add_argument("--split")
    ap.add_argument("--chave", default="train")
    ap.add_argument("--reps", type=int, nargs="+", help="só estas repetições do AD (0 = mesma semente do A0)")
    ap.add_argument("--por-duracao", action="store_true",
                    help="separa os cenários pelo nº de janelas da fase 'durante' (1, 2, 3) e mostra o efeito "
                         "total do episódio em cada grupo (rep 0, mesma semente)")
    args = ap.parse_args(argv)
    manter = set(json.loads(Path(args.split).read_text())[args.chave]) if args.split else None
    runs, gemeos = carregar(args.runs, manter), carregar(args.gemeos, manter)
    if args.por_duracao:
        print(por_duracao(runs, gemeos))
        return
    if args.reps:
        print(tabela(runs, gemeos, set(args.reps)))
    else:
        for titulo, reps in (("TODAS AS REPS", None), ("SÓ A REP 0 (mesma semente de tráfego do A0)", {0}),
                             ("SÓ AS REPS 1 E 2 (semente diferente)", {1, 2})):
            print(f"===== {titulo}")
            print(tabela(runs, gemeos, reps))
            print()


if __name__ == "__main__":
    main()
