"""Dá para tirar ruído da nota só com estatística? Testa regras de SOMA das janelas do episódio.

Só conta, sem simulação. A medida de cada janela não muda (o termo de SLA gravado); muda como as
janelas viram a nota do episódio. Regras fixadas antes de rodar (docs/PLANO_ESTABILIZACAO_AMOSTRAS.md, 10.6):

  atual      soma de todas as janelas (como hoje)
  sem_antes  soma sem as janelas da fase 'antes' (sem ataque; o SLA delas é quase só ruído).
             Cuidado: esconde o dano de SLA de uma ação tomada antes do ataque (o custo operacional
             continua contando)
  teto       cada janela limitada por baixo a −c, com c = o percentil 95 de |termo| nas janelas dos 00
             do treino (o pior que um run SEM ataque costuma ter): corta picos isolados
  pesos_fase peso por fase ∝ sinal/variância do ruído, estimados no treino (filtro casado):
             sinal = custo médio do ataque por janela da fase (00 − A0); ruído = variância por janela
             da fase na diferença entre gêmeos (A0 − A0 de novo)

Para cada regra:
  ruído      dp da diferença entre gêmeos (A0 rodado duas vezes, mesma semente), com IC 95% bootstrap
             da razão regra/atual, pareado por gêmeo
  sinal      mediana do custo do ataque, ΣR(00) − ΣR(A0), nos cenários de treino
  SNR        sinal / ruído (não depende da escala da regra)
  visíveis   fração dos cenários com custo do ataque acima do ruído mediano dos gêmeos
  teto       fração da variação de y = ΣR(AD) − ΣR(A0) (descontado o tipo de ataque) que não é ruído

Critério para ACEITAR uma regra (fixado antes): ruído cai ≥ 20% com o IC da razão abaixo de 1,
SNR sobe ≥ 20%, e o teto sobe. Senão, fica a soma atual.

Uso (na BOOK):
    PYTHONPATH="$PWD" .venv/bin/python scripts/reduzir_ruido.py --runs runs_v3 ~/espelho_v3/mint35/runs_v3 \\
        ~/espelho_v3/pc4/runs_v3 --gemeos runs_v3_gemeos ~/espelho_v3/mint35/runs_v3_gemeos \\
        ~/espelho_v3/pc4/runs_v3_gemeos --split configs/split_v3.json
"""
import argparse
import collections
import json
import random
import re
import statistics
from pathlib import Path

from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run

RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r(?P<rep>\d+)$")
CFG = RewardConfig(lam_op=0.15, rollback_bonus=0.05)
FASES = ("antes", "durante", "depois")
REGRAS = ("atual", "sem_antes", "teto", "pesos_fase")
ACEITE = dict(ruido=0.80, snr=1.20)


def janelas(pronto):
    """(termos de SLA por janela, fase de cada janela, cenário) de um run."""
    meta, rows = load_run(pronto)
    t = episode_rewards(meta["scenario"], rows, CFG)
    fases = [(r.get("resources") or {}).get("phase") or "?" for r in rows[1:]]
    return t["sla"], fases, meta["scenario"]


def carregar(raizes, manter=None):
    """{sid: {(variante, rep): (termos, fases, cenário)}} dos runs completos."""
    out = collections.defaultdict(dict)
    for raiz in map(Path, raizes):
        for pronto in raiz.glob("w*/*/pronto"):
            m = RUN.match(pronto.parent.name)
            if not m or (manter is not None and m["sid"] not in manter):
                continue
            if not ((pronto / "manifest.json").exists() and (pronto / "steps.csv").exists()):
                continue
            out[m["sid"]][(m["variant"], int(m["rep"]))] = janelas(pronto)
    return out


def _pct(v, p):
    s = sorted(v)
    return s[min(len(s) - 1, round(p * (len(s) - 1)))]


def ajustar(runs, gemeos):
    """Parâmetros das regras, estimados no treino: c do teto e os pesos por fase."""
    limpos = [abs(x) for rs in runs.values() if ("00", 0) in rs for x in rs[("00", 0)][0]]
    c = _pct(limpos, 0.95) if limpos else 1.0
    sinal, ruido = collections.defaultdict(list), collections.defaultdict(list)
    for sid, rs in runs.items():
        if ("00", 0) in rs and ("A0", 0) in rs:
            for f, a, b in zip(rs[("00", 0)][1], rs[("00", 0)][0], rs[("A0", 0)][0]):
                sinal[f].append(a - b)
        if sid in gemeos and ("A0", 0) in rs and ("A0", 0) in gemeos[sid]:
            for f, a, b in zip(rs[("A0", 0)][1], rs[("A0", 0)][0], gemeos[sid][("A0", 0)][0]):
                ruido[f].append(a - b)
    pesos = {}
    for f in set(sinal) | set(ruido):
        s = statistics.mean(sinal[f]) if sinal[f] else 0.0
        v = statistics.pvariance(ruido[f]) if len(ruido[f]) > 1 else None
        pesos[f] = max(0.0, s) / v if v else 0.0
    topo = max(pesos.values(), default=0) or 1.0
    return dict(c=c, pesos={f: w / topo for f, w in pesos.items()})


def nota(termos, fases, regra, par):
    if regra == "atual":
        return sum(termos)
    if regra == "sem_antes":
        return sum(x for x, f in zip(termos, fases) if f != "antes")
    if regra == "teto":
        return sum(max(x, -par["c"]) for x in termos)
    if regra == "pesos_fase":
        return sum(par["pesos"].get(f, 0.0) * x for x, f in zip(termos, fases))
    raise ValueError(regra)


def _razao_ic(a, b, reps=2000, seed=0):
    """IC 95% bootstrap (pareado por gêmeo) de dp(b)/dp(a)."""
    rng, n, out = random.Random(seed), len(a), []
    for _ in range(reps):
        idx = [rng.randrange(n) for _ in range(n)]
        da, db = statistics.pstdev([a[i] for i in idx]), statistics.pstdev([b[i] for i in idx])
        if da > 0:
            out.append(db / da)
    out.sort()
    return out[int(0.025 * len(out))], out[int(0.975 * len(out))]


def _metade(sid):
    import hashlib
    return int(hashlib.sha256(f"{sid}|reduzir_ruido".encode()).hexdigest(), 16) % 2


def ajustar_cruzado(runs, gemeos):
    """Parâmetros de cada cenário estimados na OUTRA metade dos cenários (evita medir no próprio ajuste)."""
    par = {}
    for m in (0, 1):
        outra = {s: v for s, v in runs.items() if _metade(s) != m}
        par[m] = ajustar(outra, {s: v for s, v in gemeos.items() if s in outra})
    return par


def medir(runs, gemeos, par_metades):
    """Métricas de cada regra; devolve {regra: dict}. `par_metades`: {0|1: parâmetros}."""
    res = {}
    pares = [s for s in runs if s in gemeos and ("A0", 0) in runs[s] and ("A0", 0) in gemeos[s]]
    ruido_atual = None
    for regra in REGRAS:
        f = lambda j, sid: nota(j[0], j[1], regra, par_metades[_metade(sid)])
        ruido = [f(gemeos[s][("A0", 0)], s) - f(runs[s][("A0", 0)], s) for s in pares]
        custo = [f(rs[("00", 0)], s) - f(rs[("A0", 0)], s) for s, rs in runs.items() if ("00", 0) in rs and ("A0", 0) in rs]
        dp = statistics.pstdev(ruido) if len(ruido) > 1 else float("nan")
        med_ruido = statistics.median(abs(x) for x in ruido) if ruido else float("nan")
        # teto: y = ΣR(AD) − ΣR(A0), descontada a média do tipo de ataque
        ys = collections.defaultdict(list)
        for s, rs in runs.items():
            if ("A0", 0) not in rs:
                continue
            ataque = str(((rs[("A0", 0)][2].get("strata") or {}).get("attack_type")))
            base = f(rs[("A0", 0)], s)
            ys[ataque] += [f(j, s) - base for (v, _), j in rs.items() if v == "AD"]
        resid = [y - statistics.mean(v) for v in ys.values() for y in v]
        var_y = statistics.pvariance(resid) if len(resid) > 1 else float("nan")
        teto = max(0.0, 1 - dp ** 2 / var_y) if var_y and var_y == var_y else float("nan")
        if regra == "atual":
            ruido_atual = ruido
        ic = _razao_ic(ruido_atual, ruido) if regra != "atual" and len(ruido) > 2 else (1.0, 1.0)
        res[regra] = dict(ruido=dp, ic=ic, sinal=statistics.median(custo) if custo else float("nan"),
                          snr=(statistics.median(custo) / dp) if custo and dp else float("nan"),
                          visiveis=sum(c > med_ruido for c in custo) / len(custo) if custo else float("nan"),
                          teto=teto, n_gemeos=len(ruido), n_cenarios=len(custo))
    return res


def relatorio(res, par_metades):
    a = res["atual"]
    L = ["parâmetros (cada metade dos cenários usa os estimados na outra):"]
    for m, par in sorted(par_metades.items()):
        L.append(f"   metade {m}: teto c = {par['c']:.3f}; pesos por fase = "
                 + ", ".join(f"{f} {par['pesos'].get(f, 0):.2f}" for f in FASES))
    L += [
         f"gêmeos: {a['n_gemeos']} | cenários 00/A0: {a['n_cenarios']}",
         "",
         f"{'regra':<11} {'ruído':>7} {'÷ atual [IC 95%]':>22} {'sinal':>7} {'SNR':>6} {'visíveis':>9} {'teto':>6}  veredito"]
    for regra in REGRAS:
        r = res[regra]
        razao = r["ruido"] / a["ruido"] if a["ruido"] else float("nan")
        ok = (regra != "atual" and razao <= ACEITE["ruido"] and r["ic"][1] < 1
              and r["snr"] >= ACEITE["snr"] * a["snr"] and r["teto"] > a["teto"])
        ver = "—" if regra == "atual" else ("ACEITA" if ok else "não")
        L.append(f"{regra:<11} {r['ruido']:>7.3f} {razao:>7.2f} [{r['ic'][0]:.2f}, {r['ic'][1]:.2f}]"
                 f"{'':>3} {r['sinal']:>7.3f} {r['snr']:>6.2f} {r['visiveis']:>8.0%} {r['teto']:>6.2f}  {ver}")
    L.append("")
    L.append("critério de aceite (fixado antes): ruído ≤ 0,80 × atual com o IC abaixo de 1, SNR ≥ 1,20 × atual, teto maior")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--gemeos", nargs="+", required=True)
    ap.add_argument("--split")
    ap.add_argument("--chave", default="train")
    args = ap.parse_args(argv)
    manter = set(json.loads(Path(args.split).read_text())[args.chave]) if args.split else None
    runs, gemeos = carregar(args.runs, manter), carregar(args.gemeos, manter)
    par = ajustar_cruzado(runs, gemeos)
    print(relatorio(medir(runs, gemeos, par), par))


if __name__ == "__main__":
    main()
