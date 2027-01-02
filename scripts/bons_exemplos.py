"""Há bons exemplos nos dados, ou só a média está ruim? (PLANO §18.9)

A média de Δ = ΣSLA(AD) − ΣSLA(A0) pode ser ruim por dois motivos muito diferentes:
  - MÉDIA RUIM COM BONS EXEMPLOS: muitos runs ruins e uma parte claramente boa — o DT, condicionado num
    retorno alto, imita a parte boa: há o que aprender;
  - SEM BONS EXEMPLOS: os runs "bons" não passam do que o ruído faz sozinho.
Régua do acaso: os gêmeos do A0 (mesmo cenário, mesma semente, rodado de novo). A fração de pares com
ruído > +x é a chance de um run parecer "ganho de x" só por sorte. Se os runs com uma ação tiverem mais
ganhos grandes que isso, os bons exemplos existem.

  python -m scripts.bons_exemplos runs_v4 ~/espelho_v4/*/runs_v4 --gemeos runs_v4_gemeos ~/espelho_v4/*/runs_v4_gemeos
"""
import argparse
import json
import re
from pathlib import Path

RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r(?P<rep>\d+)$")
RESPOSTAS = ("port_hopping", "port_remap", "filtrar_origem", "limitar_origem")
LIMIARES = (0.5, 1.0, 1.5)


def _prontos(raizes):
    out = {}
    for raiz in raizes:
        for pronto in Path(raiz).glob("w*/*/pronto"):
            m = RUN.match(pronto.parent.name)
            if m and (pronto / "steps.csv").exists():
                out.setdefault(m["sid"], {})[(m["variant"], int(m["rep"]))] = pronto
    return out


def _carregar(cen, pasta):
    from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run
    _, rows = load_run(pasta)
    sla = episode_rewards(cen, rows, RewardConfig(lam_op=0.15, rollback_bonus=0.05))["sla"]
    durante = {r["action"]["action_type"].split(":")[0] for r in rows[1:]
               if (r.get("resources") or {}).get("phase") == "durante"}
    usadas = {r["action"]["action_type"].split(":")[0] for r in rows[1:]} - {"NOTHING"}
    return sum(sla), durante, usadas


def _q(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(q * len(v)))] if v else float("nan")


def _linha(nome, v):
    if not v:
        return f"  {nome:<34} —"
    fr = " ".join(f"{sum(x > l for x in v) / len(v):6.1%}" for l in LIMIARES)
    return (f"  {nome:<34} n={len(v):>4}  p10 {_q(v, .1):+.2f}  p50 {_q(v, .5):+.2f}  p90 {_q(v, .9):+.2f}"
            f"  máx {max(v):+.2f} | > +0,5 / +1,0 / +1,5: {fr}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("raizes", nargs="+")
    p.add_argument("--gemeos", nargs="+", required=True)
    args = p.parse_args(argv)
    runs, gem = _prontos(args.raizes), _prontos(args.gemeos)

    ruido, grupos, melhores = [], {}, []
    for sid, rs in runs.items():
        if ("A0", 0) not in rs:
            continue
        try:
            cen = json.loads((rs[("A0", 0)] / "manifest.json").read_text())["scenario"]
            a0, _, _ = _carregar(cen, rs[("A0", 0)])
        except (OSError, ValueError, KeyError):
            continue
        tipo = (cen.get("strata") or {}).get("attack_type")
        if ("A0", 0) in gem.get(sid, {}):
            try:
                g, _, _ = _carregar(cen, gem[sid][("A0", 0)])
                ruido += [g - a0, a0 - g]          # simétrico: a sorte vale para os dois lados
            except (OSError, ValueError, KeyError):
                pass
        for (var, rep), pasta in rs.items():
            if var != "AD":
                continue
            try:
                s, durante, usadas = _carregar(cen, pasta)
            except (OSError, ValueError, KeyError):
                continue
            d = s - a0
            grupos.setdefault("todos os AD", []).append(d)
            resp = durante & set(RESPOSTAS)
            if not resp:
                grupos.setdefault("sem resposta durante o ataque", []).append(d)
            for x in RESPOSTAS:
                if x in durante:
                    grupos.setdefault(f"com {x} durante o ataque", []).append(d)
            if "port_remap" in durante and "filtrar_origem" not in usadas and "port_hopping" not in usadas:
                grupos.setdefault("port_remap sem filtro nem reinício", []).append(d)
            if "limitar_origem" in durante and "filtrar_origem" not in usadas and "port_hopping" not in usadas:
                grupos.setdefault("limitar sem filtro nem reinício", []).append(d)
            melhores.append((d, sid[:8], tipo, rep, sorted(usadas)))

    print("Δ = ΣSLA(AD) − ΣSLA(A0) do mesmo cenário (positivo = a defesa ajudou)")
    print("fração com ganho acima de +0,5 / +1,0 / +1,5 — compare com a linha do ACASO")
    print(_linha("ACASO (gêmeos do A0, ± ruído)", ruido))
    for g in ("todos os AD", "sem resposta durante o ataque", "com port_remap durante o ataque",
              "port_remap sem filtro nem reinício", "com limitar_origem durante o ataque",
              "limitar sem filtro nem reinício", "com filtrar_origem durante o ataque",
              "com port_hopping durante o ataque"):
        print(_linha(g, grupos.get(g, [])))
    print("\nos 12 melhores runs AD (Δ, cenário, ataque, rep, ações usadas):")
    for d, sid, tipo, rep, usadas in sorted(melhores, reverse=True)[:12]:
        print(f"  {d:+.2f}  {sid}  {tipo:<6} r{rep}  {', '.join(usadas)}")
    print("\nLeitura: se um grupo tiver fração acima de +1,0 claramente MAIOR que a do ACASO, há bons exemplos"
          " (a média é que está ruim); se for igual ou menor, os 'bons' são sorte.")


if __name__ == "__main__":
    main()
