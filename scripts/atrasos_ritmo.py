"""Onde estão as janelas atrasadas do ritmo fixo (v4, C3: captura 5 s + folga 2,5 s).

Para cada pasta de runs (uma por máquina), separa o atraso por tipo de run (00/A0 sem defesa, AD) e, no
AD, pela ação aplicada naquele passo — o atraso gravado no passo inclui processar a janela anterior,
decidir e APLICAR a ação. Mostra a fração de janelas com mais de 50 ms de atraso (o critério de 5%) e
quanto elas atrasam (mediana, p90, máximo). Serve para decidir se a folga precisa crescer, e quanto.

Uso: python scripts/atrasos_ritmo.py <runs_maquina1> [<runs_maquina2> ...]
"""
import collections
import datetime
import re
import statistics
import sys
from pathlib import Path

from coord_seg_sla.learning.reward import load_run

RUN = re.compile(r"^(?P<sid>.+?)-(?P<variant>00|A0|AD)-(?P<name>.+)-r(?P<rep>\d+)$")
LIMIAR = 0.05


def _linha(rotulo, atrasos):
    if not atrasos:
        return f"  {rotulo:<22} —"
    tarde = sorted(a for a in atrasos if a > LIMIAR)
    txt = f"  {rotulo:<22} {len(tarde) / len(atrasos):6.1%} de {len(atrasos):>5} janelas"
    if tarde:
        p90 = tarde[min(len(tarde) - 1, int(0.9 * len(tarde)))]
        txt += f" | quando atrasa: mediana {statistics.median(tarde):.2f} s, p90 {p90:.2f} s, máx {tarde[-1]:.2f} s"
    return txt


def main(raizes):
    for raiz in map(Path, raizes):
        grupos = collections.defaultdict(list)
        por_hosts = collections.defaultdict(list)
        grandes = []
        for pronto in raiz.glob("w*/*/pronto"):
            m = RUN.match(pronto.parent.name)
            if not m or not (pronto / "steps.csv").exists():
                continue
            meta, rows = load_run(pronto)
            hosts = len(((meta.get("scenario") or {}).get("network") or {}).get("switches") or ())
            for j, r in enumerate(rows[1:], 1):
                a = (r.get("resources") or {}).get("cadence_late_s")
                if a is None:
                    continue
                acao = r["action"]["action_type"].split(":")[0]
                if m["variant"] != "AD":
                    grupos["00/A0 (sem defesa)"].append(a)
                elif acao == "NOTHING":
                    grupos["AD, sem ação"].append(a)
                else:
                    grupos[f"AD, {acao}"].append(a)
                por_hosts[hosts].append(a)
                if a > 3.0:
                    grandes.append((m["sid"], m["variant"], m["name"], j, a,
                                    datetime.datetime.fromtimestamp(pronto.stat().st_mtime)))
        print(f"\n######## {raiz}")
        todos = [a for v in grupos.values() for a in v]
        print(_linha("TUDO", todos))
        for k in sorted(grupos, key=lambda k: (not k.startswith("00"), k)):
            print(_linha(k, grupos[k]))
        if len(por_hosts) > 1:
            print("  por nº de switches na topologia:")
            for h in sorted(por_hosts):
                print(_linha(f"  {h} switches", por_hosts[h]))
        if grandes:
            print(f"  atrasos > 3 s ({len(grandes)}): cenário, run, janela, atraso, hora em que o run terminou")
            for sid, var, nome, t, a, quando in sorted(grandes, key=lambda g: g[5]):
                print(f"    {sid:<14} {var}-{nome:<16} janela {t:<3} {a:5.1f} s  {quando:%d/%m %H:%M}")


if __name__ == "__main__":
    main(sys.argv[1:])
