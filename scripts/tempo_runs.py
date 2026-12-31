"""Para onde vai o tempo de um run: medição (as 6 janelas) × montagem/desmontagem da rede.

Para cada run terminado: tempo total = intervalo desde o run anterior do mesmo worker (pastas
`pronto`, na ordem em que terminaram); tempo do episódio = Σ(duration_s + processing_s) das janelas.
O resto é montagem da topologia, Snort, aquecimento, limpeza. Agrupa por tamanho da topologia.

Uso (em cada máquina, ou na BOOK sobre as pastas dela):
    PYTHONPATH="$PWD" .venv/bin/python scripts/tempo_runs.py runs_v3 runs_v3_gemeos
"""
import argparse
import csv
import json
import statistics
from pathlib import Path


def tempos(raizes, folga_max=1800):
    por_worker = {}
    for raiz in map(Path, raizes):
        for pronto in raiz.glob("w*/*/pronto"):
            por_worker.setdefault(pronto.parent.parent.name, []).append(pronto)
    out = []
    for prontos in por_worker.values():
        prontos.sort(key=lambda p: p.stat().st_mtime)
        for antes, p in zip(prontos, prontos[1:]):
            total = p.stat().st_mtime - antes.stat().st_mtime
            if not 0 < total < folga_max:          # pausa/reinício no meio: ignora
                continue
            try:
                hosts = len(json.loads((p / "manifest.json").read_text())["scenario"].get("topology") or {})
                with (p / "steps.csv").open(encoding="utf8", newline="") as f:
                    ep = sum(float(r.get("duration_s") or 0) + float(r.get("processing_s") or 0) for r in csv.DictReader(f))
            except (OSError, ValueError, KeyError):
                continue
            out.append(dict(hosts=hosts, total=total, episodio=ep, variante=p.parent.name.split("-")[1]))
    return out


def etapas(raizes):
    """{etapa: [segundos]} dos manifests que gravam `tempos` (coleta v3 depois de 31/12 16h)."""
    out = {}
    for raiz in map(Path, raizes):
        for m in raiz.glob("w*/*/pronto/manifest.json"):
            try:
                t = json.loads(m.read_text()).get("tempos") or {}
            except (OSError, ValueError):
                continue
            for k, v in t.items():
                out.setdefault(k, []).append(float(v))
    return out


def processamento(raizes):
    """{parte: [segundos por janela]} de `resources.processamento` (runs depois de 31/12 16h30)."""
    out = {}
    for raiz in map(Path, raizes):
        for st in raiz.glob("w*/*/pronto/steps.csv"):
            try:
                with st.open(encoding="utf8", newline="") as f:
                    for r in csv.DictReader(f):
                        for k, v in (json.loads(r["resources"]).get("processamento") or {}).items():
                            out.setdefault(k, []).append(float(v))
            except (OSError, ValueError, KeyError):
                continue
    return out


def ritmo(raizes, desde=None):
    """{faixa de hosts: [atraso do ritmo fixo por janela (s)]} de `resources.cadence_late_s`
    (só runs terminados depois do instante `desde`, se dado)."""
    out = {}
    for raiz in map(Path, raizes):
        for st in raiz.glob("w*/*/pronto/steps.csv"):
            try:
                if desde is not None and st.parent.stat().st_mtime < desde:
                    continue
                hosts = len(json.loads((st.parent / "manifest.json").read_text())["scenario"].get("topology") or {})
                with st.open(encoding="utf8", newline="") as f:
                    for r in csv.DictReader(f):
                        v = json.loads(r["resources"]).get("cadence_late_s")
                        if v is not None:
                            out.setdefault(faixa(hosts), []).append(float(v))
            except (OSError, ValueError, KeyError):
                continue
    return out


def _q(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(q * len(v)))]


def faixa(h):
    return "<=10" if h <= 10 else "11-25" if h <= 25 else "26-40" if h <= 40 else ">40"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("raizes", nargs="+")
    p.add_argument("--desde-min", type=float, default=None,
                   help="ritmo só dos runs terminados nos últimos N minutos (p.ex. depois de uma mudança)")
    args = p.parse_args(argv)
    t = tempos(args.raizes)
    if not t:
        print("nenhum par de runs consecutivos ainda")
        return
    print(f"{'hosts':<7} {'runs':>5} {'total (min)':>11} {'episódio (min)':>14} {'resto (min)':>11} {'resto %':>8}")
    for f in ("<=10", "11-25", "26-40", ">40", "todos"):
        g = [x for x in t if f == "todos" or faixa(x["hosts"]) == f]
        if not g:
            continue
        tot = statistics.median(x["total"] for x in g) / 60
        ep = statistics.median(x["episodio"] for x in g) / 60
        print(f"{f:<7} {len(g):>5} {tot:>11.1f} {ep:>14.1f} {tot - ep:>11.1f} {(tot - ep) / tot:>8.0%}")
    e = etapas(args.raizes)
    if e:
        print()
        print(f"ETAPAS (mediana em segundos, {len(e.get('run_total', []))} runs com registro)")
        total = statistics.median(e["run_total"]) if e.get("run_total") else None
        for k in sorted(e, key=lambda k: -statistics.median(e[k])):
            m = statistics.median(e[k])
            parte = f"{m / total:6.0%}" if total and k != "run_total" else ""
            print(f"  {k:<32} {m:7.1f} s {parte}")
    import time as _time
    rt = ritmo(args.raizes, None if args.desde_min is None else _time.time() - 60 * args.desde_min)
    if rt:
        print()
        extra = f", só runs dos últimos {args.desde_min:g} min" if args.desde_min else ""
        print(f"RITMO FIXO: atraso de cada janela sobre o período configurado (s{extra})")
        print(f"  {'hosts':<7} {'janelas':>7} {'no prazo':>8} {'mediana':>8} {'p90':>6} {'máx':>6}")
        for f in ("<=10", "11-25", "26-40", ">40"):
            if f in rt:
                v = rt[f]
                print(f"  {f:<7} {len(v):>7} {sum(x <= 0.05 for x in v) / len(v):>8.0%} {statistics.median(v):>8.2f}"
                      f" {_q(v, 0.9):>6.2f} {max(v):>6.2f}")
    pr = processamento(args.raizes)
    if pr:
        print()
        print(f"PROCESSAMENTO DE CADA JANELA (mediana; {len(pr.get('leitura_pcap', []))} janelas com registro)")
        for k in sorted(pr, key=lambda k: -statistics.median(pr[k])):
            un = "pacotes" if k == "pacotes" else "s"
            print(f"  {k:<32} {statistics.median(pr[k]):9.1f} {un}")


if __name__ == "__main__":
    main()
