"""Instabilidade da medição sem ataque e sem ação, em TODOS os runs 00 (PLANO §18.3).

Os gêmeos medem o ruído direito, mas são poucos (8 pares grandes da v4). Todo cenário tem um 00: rede limpa,
sem ataque, sem ação. Numa medição estável, o termo de SLA desse run quase não muda de uma janela para a
seguinte; quanto mais ele pula, mais instável estava a máquina. A medida é a média de |SLA(t) − SLA(t−1)| nas
janelas do 00 — uma por cenário, para centenas de cenários da v3 e da v4, com máquina, porte e hora.

  medir (em cada máquina):  python -m scripts.instabilidade_00 medir > /tmp/inst_<maq>.json
  comparar (na BOOK):       python -m scripts.instabilidade_00 comparar /tmp/inst_*.json [--ocioso "2027-01-02 11:45|2027-01-02 13:15"]
"""
import argparse
import datetime
import json
import re
import socket
import statistics
import sys
from pathlib import Path

RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r(?P<rep>\d+)$")


def _runs_00(raiz):
    from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run
    out = []
    for pronto in Path(raiz).glob("w*/*-00-*/pronto"):
        m = RUN.match(pronto.parent.name)
        if not m or m["variant"] != "00" or not (pronto / "steps.csv").exists():
            continue
        try:
            cen = json.loads((pronto / "manifest.json").read_text())["scenario"]
            _, rows = load_run(pronto)
            sla = episode_rewards(cen, rows, RewardConfig(lam_op=0.15, rollback_bonus=0.05))["sla"]
        except (OSError, ValueError, KeyError):
            continue
        if len(sla) < 3:
            continue
        saltos = [abs(b - a) for a, b in zip(sla, sla[1:])]
        st = cen.get("strata") or {}
        out.append(dict(sid=m["sid"], porte=st.get("size"), hosts=st.get("n_hosts"),
                        salto=statistics.mean(saltos), t=pronto.stat().st_mtime))
    return out


def medir():
    json.dump(dict(maquina=socket.gethostname(), v3=_runs_00("runs_v3"), v4=_runs_00("runs_v4")), sys.stdout)
    print()


def _faixa(t):
    h = datetime.datetime.fromtimestamp(t).hour
    return "0h–7h" if h < 7 else "7h–12h" if h < 12 else "12h–18h" if h < 18 else "18h–24h"


def comparar(caminhos, ocioso=None, desde=None):
    linhas = []
    for c in caminhos:
        try:
            m = json.loads(Path(c).read_text())
        except (OSError, ValueError) as erro:
            print(f"aviso: não li {c} ({erro})")
            continue
        for versao in ("v3", "v4"):
            for r in m[versao]:
                if versao == "v4" and desde is not None and r["t"] < desde:
                    continue
                linhas.append(dict(r, versao=versao, maquina=m["maquina"][:6]))
    if desde is not None:
        print("v4 só com os 00 terminados desde " + datetime.datetime.fromtimestamp(desde).strftime("%d/%m %H:%M"))

    def resumo(rs):
        v = sorted(r["salto"] for r in rs)
        if not v:
            return "—"
        return f"{statistics.median(v):.3f} (n={len(v):>3})"

    print("Instabilidade do 00 = média de |SLA(t) − SLA(t−1)| no run limpo (mediana entre cenários; menor = mais estável)")
    print(f"\n{'máquina':<8} {'porte':<6} {'v3':>14} {'v4':>14}")
    for maq in sorted({r["maquina"] for r in linhas}):
        for porte in ("small", "large"):
            a = [r for r in linhas if r["maquina"] == maq and r["porte"] == porte and r["versao"] == "v3"]
            b = [r for r in linhas if r["maquina"] == maq and r["porte"] == porte and r["versao"] == "v4"]
            if a or b:
                print(f"{maq:<8} {porte:<6} {resumo(a):>14} {resumo(b):>14}")

    print("\npor faixa de horário (hora da máquina), só cenários GRANDES:")
    print(f"{'máquina':<8} {'versão':<6} " + " ".join(f"{f:>15}" for f in ("0h–7h", "7h–12h", "12h–18h", "18h–24h")))
    for maq in sorted({r["maquina"] for r in linhas}):
        for versao in ("v3", "v4"):
            rs = [r for r in linhas if r["maquina"] == maq and r["versao"] == versao and r["porte"] == "large"]
            if rs:
                print(f"{maq:<8} {versao:<6} " + " ".join(
                    f"{resumo([r for r in rs if _faixa(r['t']) == f]):>15}" for f in ("0h–7h", "7h–12h", "12h–18h", "18h–24h")))

    if ocioso:
        ini, fim = (datetime.datetime.strptime(x.strip(), "%Y-%m-%d %H:%M").timestamp() for x in ocioso.split("|"))
        print(f"\nv4, BOOK, grandes: máquina sem uso ({ocioso}) × em uso no mesmo dia")
        rs = [r for r in linhas if r["versao"] == "v4" and r["maquina"].startswith("BOOK") and r["porte"] == "large"]
        dentro = [r for r in rs if ini <= r["t"] < fim]
        fora = [r for r in rs if not ini <= r["t"] < fim]
        print(f"  sem uso: {resumo(dentro)} | em uso: {resumo(fora)}")
        v3 = [r for r in linhas if r["versao"] == "v3" and r["maquina"].startswith("BOOK") and r["porte"] == "large"]
        print(f"  referência v3, BOOK, grandes: {resumo(v3)}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("medir")
    c = sub.add_parser("comparar")
    c.add_argument("jsons", nargs="+")
    c.add_argument("--desde", default=None, help="'AAAA-MM-DD HH:MM': só os 00 da v4 terminados depois")
    c.add_argument("--ocioso", default=None, help="'AAAA-MM-DD HH:MM|AAAA-MM-DD HH:MM' em que a BOOK ficou sem uso")
    args = p.parse_args(argv)
    if args.cmd == "medir":
        medir()
    else:
        desde = datetime.datetime.strptime(args.desde, "%Y-%m-%d %H:%M").timestamp() if args.desde else None
        comparar(args.jsons, args.ocioso, desde)


if __name__ == "__main__":
    main()
