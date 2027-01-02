"""Efeito de CADA ação (não do run), separado por alvo: na vítima durante o ataque, ou fora dela (PLANO §18.11).

Por run, cada Δ mistura 5–8 ações e um A0 só. Aqui, cada ação aplicada vira um caso:
  - só a rep 0 do AD (mesma semente de tráfego do A0), janela a janela;
  - D(t) = SLA_AD(t) − SLA_A0(t); a ação entra logo antes da janela t (action_timing: window);
  - efeito da ação = média de D(t), D(t+1), D(t+2) − D(t−1)  (desconta o que as ações anteriores já tinham mudado);
  - alvo: o grupo da ação está entre as vítimas da janela t (verdade gravada) × não está;
  - régua do acaso: a mesma conta nos gêmeos do A0 (A0 de novo − A0), em todo t possível.
Leitura: um tipo de ação NA VÍTIMA com efeito médio > 0 e fração de casos > +0,3 bem acima do acaso → existem
ações boas nos dados, no lugar certo; se só aparece fora da vítima ou não aparece, faltam.

  python -m scripts.efeito_por_acao runs_v4 ~/espelho_v4/*/runs_v4 --gemeos runs_v4_gemeos ~/espelho_v4/*/runs_v4_gemeos
"""
import argparse
import collections
import json
import random
import re
import statistics
from pathlib import Path

RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r(?P<rep>\d+)$")
LIMIAR = 0.3


def _prontos(raizes):
    out = {}
    for raiz in raizes:
        for pronto in Path(raiz).glob("w*/*/pronto"):
            m = RUN.match(pronto.parent.name)
            if m and (pronto / "steps.csv").exists():
                out.setdefault(m["sid"], {})[(m["variant"], int(m["rep"]))] = pronto
    return out


def _carregar(cen, pasta):
    import csv
    from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run
    _, rows = load_run(pasta)
    sla = episode_rewards(cen, rows, RewardConfig(lam_op=0.15, rollback_bonus=0.05))["sla"]
    with (Path(pasta) / "steps.csv").open(encoding="utf8", newline="") as f:   # load_run não traz a verdade
        verdade = [json.loads(r.get("ground_truth") or "{}") for r in csv.DictReader(f)]
    for r, v in zip(rows, verdade):
        r["truth"] = v
    return sla, rows[1:]


def _efeito(d, t):
    fim = [d[k] for k in range(t, min(t + 3, len(d)))]
    return statistics.mean(fim) - d[t - 1] if fim and t >= 1 else None


def _ic(v, n=2000):
    rng = random.Random(0)
    m = sorted(statistics.mean(rng.choices(v, k=len(v))) for _ in range(n))
    return m[int(0.025 * n)], m[int(0.975 * n)]


def _linha(nome, v, acaso_frac):
    if len(v) < 5:
        return f"  {nome:<38} n={len(v):>3}  —"
    lo, hi = _ic(v)
    fr = sum(x > LIMIAR for x in v) / len(v)
    return (f"  {nome:<38} n={len(v):>3}  {statistics.mean(v):+.3f} [{lo:+.3f}; {hi:+.3f}]  "
            f"> +{LIMIAR}: {fr:5.1%} (acaso {acaso_frac:5.1%})")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("raizes", nargs="+")
    p.add_argument("--gemeos", nargs="+", required=True)
    args = p.parse_args(argv)
    runs, gem = _prontos(args.raizes), _prontos(args.gemeos)

    acaso, casos = [], collections.defaultdict(list)
    for sid, rs in runs.items():
        if ("A0", 0) not in rs:
            continue
        try:
            cen = json.loads((rs[("A0", 0)] / "manifest.json").read_text())["scenario"]
            a0, _ = _carregar(cen, rs[("A0", 0)])
            nomes = sorted({spec["default_path_switch"] for spec in cen["topology"].values()})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        if ("A0", 0) in gem.get(sid, {}):
            try:
                g, _ = _carregar(cen, gem[sid][("A0", 0)])
                if len(g) == len(a0):
                    d = [x - y for x, y in zip(g, a0)]
                    acaso += [e for t in range(1, len(d)) if (e := _efeito(d, t)) is not None]
                    acaso += [-e for t in range(1, len(d)) if (e := _efeito(d, t)) is not None]
            except (OSError, ValueError, KeyError):
                pass
        if ("AD", 0) not in rs:
            continue
        try:
            sla, rows = _carregar(cen, rs[("AD", 0)])
        except (OSError, ValueError, KeyError):
            continue
        if len(sla) != len(a0):
            continue
        d = [x - y for x, y in zip(sla, a0)]
        tipo = (cen.get("strata") or {}).get("attack_type")
        for t, r in enumerate(rows):
            kind = r["action"]["action_type"].split(":")[0]
            if kind in ("NOTHING", "rollback") or t < 1:
                continue
            e = _efeito(d, t)
            if e is None:
                continue
            fase = (r.get("resources") or {}).get("phase")
            vitimas = set((r.get("truth") or {}).get("victim") or [])
            i = r["action"].get("entity_index")
            alvo = nomes[i] if isinstance(i, int) and 0 <= i < len(nomes) else None
            if fase == "durante" and alvo in vitimas:
                lugar = "NA VÍTIMA, durante o ataque"
            elif fase == "durante":
                lugar = "fora da vítima, durante o ataque"
            else:
                lugar = "fora do ataque"
            casos[(kind, lugar)].append(e)
            casos[("TODAS", lugar)].append(e)
            casos[(f"{kind} [{tipo}]", lugar)].append(e)

    frac = sum(x > LIMIAR for x in acaso) / len(acaso) if acaso else float("nan")
    print(f"efeito por ação = média D(t..t+2) − D(t−1), rep 0 (mesma semente do A0); acaso: gêmeos (n={len(acaso)}),"
          f" > +{LIMIAR} em {frac:.1%}")
    lugares = ("NA VÍTIMA, durante o ataque", "fora da vítima, durante o ataque", "fora do ataque")
    tipos = sorted({k for k, _ in casos if "[" not in k and k != "TODAS"}, key=lambda k: -len(casos[(k, lugares[0])]))
    for kind in ["TODAS"] + tipos:
        print(f"\n{kind}")
        for lugar in lugares:
            print(_linha(lugar, casos.get((kind, lugar), []), frac))
    print("\nNA VÍTIMA, por tipo de ataque (só combinações com ≥ 5 casos):")
    for (k, lugar), v in sorted(casos.items()):
        if "[" in k and lugar == lugares[0] and len(v) >= 5:
            print(_linha(k, v, frac))


if __name__ == "__main__":
    main()
