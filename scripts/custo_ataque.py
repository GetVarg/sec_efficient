"""Onde o ataque aparece pouco na medição: custo do ataque ΣSLA(00) − ΣSLA(A0) por estrato do cenário.

Só diagnóstico (não muda nada). Para cada cenário do conjunto pedido, o custo do ataque é a perda de
SLA do A0 em relação ao 00 do mesmo cenário. Mostra, por estrato (tipo de ataque, perfil, família,
tamanho, faixa de carga), a mediana do custo e a fração de cenários abaixo do ruído dos gêmeos; e,
nos cenários abaixo do ruído, em que fase a diferença aparece e se o A0 chega a violar o SLA.

Uso:
    PYTHONPATH="$PWD" .venv/bin/python scripts/custo_ataque.py runs_v3 ~/espelho_v3/mint35/runs_v3 \\
        ~/espelho_v3/pc4/runs_v3 --split configs/split_v3.json --chave train
"""
import argparse
import collections
import json
import re
import statistics
from pathlib import Path

from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run

RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0)-nothing-r0$")
RUIDO = 0.306
CFG = RewardConfig(lam_op=0.15, rollback_bonus=0.05)
ESTRATOS = ("attack_type", "profile", "family", "size", "band")


def custos(roots, manter=None):
    pares = collections.defaultdict(dict)
    for raiz in map(Path, roots):
        for pronto in raiz.glob("w*/*/pronto"):
            m = RUN.match(pronto.parent.name)
            if m and (manter is None or m["sid"] in manter) and (pronto / "steps.csv").exists():
                pares[m["sid"]][m["variant"]] = pronto
    out = []
    for sid, v in pares.items():
        if "00" not in v or "A0" not in v:
            continue
        meta, r00 = load_run(v["00"])
        _, ra0 = load_run(v["A0"])
        cen = meta["scenario"]
        t00, ta0 = episode_rewards(cen, r00, CFG), episode_rewards(cen, ra0, CFG)
        fases = [(r.get("resources") or {}).get("phase") or "?" for r in ra0[1:]]
        por_fase = collections.defaultdict(float)
        for f, a, b in zip(fases, t00["sla"], ta0["sla"]):
            por_fase[f] += a - b
        out.append(dict(sid=sid, custo=sum(t00["sla"]) - sum(ta0["sla"]), fases=dict(por_fase),
                        viola_a0=any(x > 0 for x in ta0["c_mag"]), strata=cen.get("strata") or {}))
    return out


def relatorio(linhas):
    L = [f"{len(linhas)} cenários; custo do ataque mediano {statistics.median(x['custo'] for x in linhas):.3f}; "
         f"{sum(x['custo'] < RUIDO for x in linhas) / len(linhas):.0%} abaixo do ruído ({RUIDO})"]
    for e in ESTRATOS:
        L.append(f"\npor {e}:   n   mediana   abaixo do ruído")
        grupos = collections.defaultdict(list)
        for x in linhas:
            grupos[str(x["strata"].get(e))].append(x["custo"])
        for k, v in sorted(grupos.items(), key=lambda kv: statistics.median(kv[1])):
            L.append(f"   {k:<12} {len(v):>4}   {statistics.median(v):+.3f}   {sum(c < RUIDO for c in v) / len(v):>5.0%}")
    baixos = [x for x in linhas if x["custo"] < RUIDO]
    if baixos:
        L.append(f"\nnos {len(baixos)} abaixo do ruído:")
        L.append(f"   o A0 nem chega a violar o SLA em nenhuma janela: {sum(not x['viola_a0'] for x in baixos)}")
        for f in ("antes", "durante", "depois"):
            vals = [x["fases"].get(f, 0.0) for x in baixos]
            L.append(f"   custo na fase {f:<8} mediana {statistics.median(vals):+.3f}")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--split")
    ap.add_argument("--chave", default="train")
    args = ap.parse_args(argv)
    manter = set(json.loads(Path(args.split).read_text())[args.chave]) if args.split else None
    print(relatorio(custos(args.roots, manter)))


if __name__ == "__main__":
    main()
