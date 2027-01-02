"""O ataque machuca a REDE ou a MÁQUINA? Carga da CPU por tipo de ataque (só diagnóstico, só conta).

No Mininet todos os hosts dividem a CPU da máquina: um atacante pesado pode deixar tudo mais lento
(servidores e sonda) sem que a rede seja o gargalo — um "dano" que não existiria numa rede real.

Para cada cenário de treino, compara a carga da máquina (load1 ÷ nº de CPUs, gravada em cada janela)
do A0 com a da MESMA janela do 00 do mesmo cenário (mesma máquina, sem ataque), nas fases 'durante' e
'depois' (o load1 é uma média de 1 minuto: atrasa e suaviza; o 'depois' pega o atraso). Por tipo de
ataque: o aumento de carga e a correlação (Spearman) entre esse aumento e o custo do ataque no SLA.
Se os ataques que mais machucam o SLA também são os que mais sobem a carga, parte do dano é da máquina.

Uso (na BOOK):
    PYTHONPATH="$PWD" .venv/bin/python scripts/carga_por_ataque.py runs_v3 ~/espelho_v3/mint35/runs_v3 \\
        ~/espelho_v3/pc4/runs_v3 --split configs/split_v3.json
"""
import argparse
import collections
import json
import re
import statistics
from pathlib import Path

RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0)-nothing-r0$")


def ler(pronto):
    from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run
    meta, rows = load_run(pronto)
    res = [r.get("resources") or {} for r in rows]
    carga = [x["load1"] / x["cpus"] if x.get("load1") is not None and x.get("cpus") else None for x in res]
    t = episode_rewards(meta["scenario"], rows, RewardConfig(lam_op=0.15, rollback_bonus=0.05))
    return dict(carga=carga, fases=[x.get("phase") for x in res], sla=sum(t["sla"]),
                ataque=str((meta["scenario"].get("strata") or {}).get("attack_type")),
                maquina=Path(pronto).parents[2].parent.name)


def _rank(v):
    o = sorted(range(len(v)), key=v.__getitem__)
    r = [0.0] * len(v)
    for i, k in enumerate(o):
        r[k] = float(i)
    return r


def spearman(x, y):
    if len(x) < 4:
        return float("nan")
    rx, ry = _rank(x), _rank(y)
    mx, my = statistics.mean(rx), statistics.mean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return num / den if den else float("nan")


def tabela(roots, manter=None):
    pares = collections.defaultdict(dict)
    for raiz in map(Path, roots):
        for pronto in raiz.glob("w*/*/pronto"):
            m = RUN.match(pronto.parent.name)
            if m and (manter is None or m["sid"] in manter) and (pronto / "steps.csv").exists():
                pares[m["sid"]][m["variant"]] = ler(pronto)
    linhas = []
    for sid, p in pares.items():
        if "00" not in p or "A0" not in p:
            continue
        a, z = p["A0"], p["00"]
        sobe = [ca - cz for ca, cz, f in zip(a["carga"], z["carga"], a["fases"])
                if f in ("durante", "depois") and ca is not None and cz is not None]
        if sobe:
            linhas.append(dict(ataque=a["ataque"], sobe=statistics.mean(sobe), custo=z["sla"] - a["sla"],
                               carga_a0=max(c for c in a["carga"] if c is not None)))
    L = [f"{len(linhas)} cenários (A0 − 00, mesma janela, fases 'durante' e 'depois'; carga = load1 ÷ CPUs)",
         "ataque     n   aumento de carga (mediana)   carga máx. do A0 (mediana)   custo no SLA (mediana)   ρ(aumento, custo)"]
    por = collections.defaultdict(list)
    for x in linhas:
        por[x["ataque"]].append(x)
    for ataque, v in sorted(por.items(), key=lambda kv: -statistics.median(x["sobe"] for x in kv[1])):
        L.append(f"{ataque:<8} {len(v):>4}   {statistics.median(x['sobe'] for x in v):>+14.3f}"
                 f"   {statistics.median(x['carga_a0'] for x in v):>24.2f}"
                 f"   {statistics.median(x['custo'] for x in v):>22.3f}"
                 f"   {spearman([x['sobe'] for x in v], [x['custo'] for x in v]):>+14.2f}")
    if linhas:
        L.append(f"\ntodos: ρ(aumento de carga, custo do ataque) = "
                 f"{spearman([x['sobe'] for x in linhas], [x['custo'] for x in linhas]):+.2f}; "
                 f"{sum(x['carga_a0'] > 1 for x in linhas)} cenários com o A0 passando de 1 (mais trabalho que CPUs)")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--split")
    ap.add_argument("--chave", default="train")
    args = ap.parse_args(argv)
    manter = set(json.loads(Path(args.split).read_text())[args.chave]) if args.split else None
    print(tabela(args.roots, manter))


if __name__ == "__main__":
    main()
