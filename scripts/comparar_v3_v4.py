"""A v4 mede tão bem quanto a v3 e mostra mais o ataque? Confere, no meio da coleta, se a v4 pode seguir
como a coleta definitiva (PLANO §18 — critérios fixados ANTES de rodar este script).

Por que não basta o monitor: a regra do vigia compara a mediana de |ruído A0| da v4 com a da v3 (0,306),
mas (1) a BOOK agora só pega cenários GRANDES, e o ruído cresce com o tamanho da rede; (2) o ataque da v4
dura 3–4 janelas (v3: 1–3), então o ruído do EPISÓDIO soma mais janelas. A comparação justa é por
janela e dentro do mesmo porte de cenário.

  medir (em cada máquina, como pedro):  python -m scripts.comparar_v3_v4 medir > /tmp/cmp_<maq>.json
      lê runs_v3 + runs_v3_gemeos e runs_v4 + runs_v4_gemeos; grava, por par de gêmeos, o |Δ| de cada
      janela do A0 e do 00, o sinal do ataque e o porte; e, nos AD da v4, quais ações foram aplicadas.
  comparar (na BOOK):  python -m scripts.comparar_v3_v4 comparar /tmp/cmp_*.json

Critérios (PLANO §18):
  R1 ruído por janela do A0, por porte (small/large), v4 ≤ 1,2 × v3 — só vale com ≥ 5 pares dos dois lados;
  R2 sinal ÷ ruído do episódio (mediana do sinal 00 − A0 ÷ mediana de |ruído A0|), v4 ≥ v3, no geral;
  R3 as ações novas aparecem nos dados: cada uma de port_remap, filtrar_origem, limitar_origem em ≥ 5%
     dos runs AD da v4 (senão o DT não tem exemplos para aprender a usá-las).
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
NOVAS = ("port_remap", "filtrar_origem", "limitar_origem")
RESPOSTAS = ("port_hopping",) + NOVAS


def _prontos(raiz):
    out = {}
    for pronto in Path(raiz).glob("w*/*/pronto"):
        m = RUN.match(pronto.parent.name)
        if m and (pronto / "steps.csv").exists():
            out[(m["sid"], m["variant"], int(m["rep"]))] = pronto
    return out


def _sla(cenario, pasta):
    from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run
    _, rows = load_run(pasta)
    sla = episode_rewards(cenario, rows, RewardConfig(lam_op=0.15, rollback_bonus=0.05))["sla"]
    fases = [(r.get("resources") or {}).get("phase") or "?" for r in rows[1:]]
    return sla, fases


def pares(raiz, raiz_g):
    """Gêmeos: para cada cenário com A0 e 00 repetidos, o |Δ| por janela e o sinal do ataque."""
    runs, runs_g = _prontos(raiz), _prontos(raiz_g)
    out = []
    for (sid, var, rep), pasta_g in sorted(runs_g.items()):
        if var != "A0" or rep != 0 or not all(k in runs for k in ((sid, "A0", 0), (sid, "00", 0))) \
                or (sid, "00", 0) not in runs_g:
            continue
        try:
            cen = json.loads((runs[(sid, "A0", 0)] / "manifest.json").read_text())["scenario"]
            a, fases = _sla(cen, runs[(sid, "A0", 0)])
            b, _ = _sla(cen, pasta_g)
            c, _ = _sla(cen, runs[(sid, "00", 0)])
            d, _ = _sla(cen, runs_g[(sid, "00", 0)])
        except (OSError, ValueError, KeyError):
            continue
        if len(a) != len(b) or len(c) != len(d):
            continue
        st = cen.get("strata") or {}
        out.append(dict(sid=sid, porte=st.get("size"), tipo=st.get("attack_type"),
                        hosts=st.get("n_hosts"),
                        delta_a0=[abs(x - y) for x, y in zip(a, b)], fases=fases,
                        delta_00=[abs(x - y) for x, y in zip(c, d)],
                        ruido_a0=sum(b) - sum(a), sinal=sum(c) - sum(a),
                        t=pasta_g.stat().st_mtime))
    return out


def acoes(raiz):
    """Nos AD: em quantos runs cada tipo de ação aparece (e quantas vezes durante o ataque)."""
    from coord_seg_sla.learning.reward import load_run
    total, com, durante = 0, {}, {}
    for (sid, var, rep), pasta in _prontos(raiz).items():
        if var != "AD":
            continue
        try:
            _, rows = load_run(pasta)
        except (OSError, ValueError):
            continue
        total += 1
        vistos = set()
        for r in rows[1:]:
            tipo = r["action"]["action_type"].split(":")[0]
            vistos.add(tipo)
            if (r.get("resources") or {}).get("phase") == "durante":
                durante[tipo] = durante.get(tipo, 0) + 1
        for tipo in vistos:
            com[tipo] = com.get(tipo, 0) + 1
    return dict(runs_ad=total, runs_com=com, durante=durante)


def medir():
    out = dict(maquina=socket.gethostname(), v3=pares("runs_v3", "runs_v3_gemeos"),
               v4=pares("runs_v4", "runs_v4_gemeos"), acoes_v4=acoes("runs_v4"))
    json.dump(out, sys.stdout)
    print()


def _med(v):
    return statistics.median(v) if v else None


def _f(v, fmt="{:.3f}"):
    return fmt.format(v) if v is not None else "—"


def comparar(caminhos, desde=None):
    v3, v4, ac = [], [], []
    for c in caminhos:
        try:
            m = json.loads(Path(c).read_text())
        except (OSError, ValueError) as erro:
            print(f"aviso: não li {c} ({erro})")
            continue
        for p in m["v3"]:
            v3.append(dict(p, maquina=m["maquina"]))
        for p in m["v4"]:
            if desde is None or (p.get("t") or 0) >= desde:
                v4.append(dict(p, maquina=m["maquina"]))
        ac.append(m["acoes_v4"])
    print(f"pares de gêmeos: v3 {len(v3)} | v4 {len(v4)}"
          + (" (v4 só desde " + datetime.datetime.fromtimestamp(desde).strftime("%d/%m %H:%M") + ")" if desde else ""))

    # ---- R1: ruído por janela, por porte
    print("\nR1 — ruído POR JANELA do A0 (média de |Δ| nas janelas de cada par; mediana entre pares), por porte")
    print(f"  {'porte':<7} {'v3 (n)':>14} {'v4 (n)':>14} {'v4 ÷ v3':>8}  {'00 v3':>7} {'00 v4':>7}  veredito")
    r1 = []
    for porte in ("small", "large"):
        a = [statistics.mean(p["delta_a0"]) for p in v3 if p["porte"] == porte]
        b = [statistics.mean(p["delta_a0"]) for p in v4 if p["porte"] == porte]
        c = [statistics.mean(p["delta_00"]) for p in v3 if p["porte"] == porte]
        d = [statistics.mean(p["delta_00"]) for p in v4 if p["porte"] == porte]
        razao = _med(b) / _med(a) if a and b and _med(a) else None
        if len(a) < 5 or len(b) < 5:
            ver = "sem dado suficiente (< 5 pares)"
        else:
            ok = razao <= 1.2
            r1.append(ok)
            ver = "PASSA" if ok else "FALHA"
        print(f"  {porte:<7} {_f(_med(a)):>8} ({len(a):>3}) {_f(_med(b)):>8} ({len(b):>3}) "
              f"{_f(razao, '{:.2f}'):>8}  {_f(_med(c)):>7} {_f(_med(d)):>7}  {ver}")
    print("  por fase (todas as janelas, média de |Δ|):")
    for fase in ("antes", "durante", "depois"):
        a = [x for p in v3 for x, f in zip(p["delta_a0"], p["fases"]) if f == fase]
        b = [x for p in v4 for x, f in zip(p["delta_a0"], p["fases"]) if f == fase]
        print(f"    {fase:<8} v3 {_f(statistics.mean(a) if a else None)} ({len(a)} jan.) | "
              f"v4 {_f(statistics.mean(b) if b else None)} ({len(b)} jan.)")

    # ---- R2: sinal ÷ ruído no episódio
    print("\nR2 — sinal do ataque ÷ ruído do episódio (medianas)")
    snr = {}
    for nome, ps in (("v3", v3), ("v4", v4)):
        s = _med([p["sinal"] for p in ps])
        r = _med([abs(p["ruido_a0"]) for p in ps])
        snr[nome] = s / r if s is not None and r else None
        print(f"  {nome}: sinal {_f(s)} | |ruído A0| {_f(r)} | sinal ÷ ruído {_f(snr[nome], '{:.1f}')}×")
        for porte in ("small", "large"):
            sp = _med([p["sinal"] for p in ps if p["porte"] == porte])
            rp = _med([abs(p["ruido_a0"]) for p in ps if p["porte"] == porte])
            n = sum(p["porte"] == porte for p in ps)
            print(f"      {porte:<6} (n={n:>2}) sinal {_f(sp)} | |ruído A0| {_f(rp)} | "
                  f"÷ {_f(sp / rp if sp is not None and rp else None, '{:.1f}')}×")
    r2 = snr["v3"] is not None and snr["v4"] is not None and snr["v4"] >= snr["v3"]
    print(f"  veredito: {'PASSA' if r2 else 'FALHA' if snr['v4'] is not None else 'sem dado'}")

    # ---- R3: ações novas nos dados
    total = sum(a["runs_ad"] for a in ac)
    com, dur = {}, {}
    for a in ac:
        for k, v in a["runs_com"].items():
            com[k] = com.get(k, 0) + v
        for k, v in a["durante"].items():
            dur[k] = dur.get(k, 0) + v
    print(f"\nR3 — ações nos {total} runs AD da v4 (runs em que aparece ≥ 1 vez | vezes durante o ataque)")
    for k in sorted(com, key=lambda k: -com[k]):
        marca = "  ← nova" if k in NOVAS else ""
        print(f"  {k:<18} {com[k] / total if total else 0:6.1%} | {dur.get(k, 0):>5}{marca}")
    r3 = total > 0 and all(com.get(k, 0) / total >= 0.05 for k in NOVAS)
    print(f"  veredito: {'PASSA' if r3 else 'FALHA'} (cada ação nova em ≥ 5% dos AD)")

    print("\n=== VEREDITO (PLANO §18)")
    if not r1:
        print("  R1 sem dado suficiente em nenhum porte: esperar mais gêmeos")
    tudo = bool(r1) and all(r1) and r2 and r3
    print(f"  R1 {'PASSA' if r1 and all(r1) else 'FALHA' if r1 else '—'} | R2 {'PASSA' if r2 else 'FALHA'} | "
          f"R3 {'PASSA' if r3 else 'FALHA'}  →  "
          + ("A v4 SEGUE como coleta definitiva (os portões finais continuam: validar_coleta e aprendibilidade)"
             if tudo else "NÃO CONFIRMADA: ver qual critério falhou antes de seguir"))


def detalhe(caminhos, porte="large"):
    """Cada par de gêmeos do porte pedido: máquina, hora, hosts, ataque e o |Δ| médio por fase."""
    import datetime
    for c in caminhos:
        m = json.loads(Path(c).read_text())
        for versao in ("v3", "v4"):
            for p in m[versao]:
                if p["porte"] != porte:
                    continue
                fases = {}
                for x, f in zip(p["delta_a0"], p["fases"]):
                    fases.setdefault(f, []).append(x)
                quando = datetime.datetime.fromtimestamp(p["t"]).strftime("%d/%m %H:%M") if p.get("t") else "?"
                print(f"{versao}  {m['maquina'][:6]:<6} {quando}  {str(p.get('hosts')):>3} hosts  {p['tipo']:<6}"
                      f"  A0/jan {statistics.mean(p['delta_a0']):.3f}  00/jan {statistics.mean(p['delta_00']):.3f}"
                      f"  |ruído A0| {abs(p['ruido_a0']):.2f}  sinal {p['sinal']:+.2f}  "
                      + "  ".join(f"{f} {statistics.mean(v):.2f}" for f, v in sorted(fases.items())))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("medir")
    c = sub.add_parser("comparar")
    c.add_argument("jsons", nargs="+")
    c.add_argument("--desde", default=None, help="'AAAA-MM-DD HH:MM': só os pares da v4 terminados depois")
    d = sub.add_parser("detalhe")
    d.add_argument("jsons", nargs="+")
    d.add_argument("--porte", default="large")
    args = p.parse_args(argv)
    if args.cmd == "medir":
        medir()
    elif args.cmd == "detalhe":
        detalhe(args.jsons, args.porte)
    else:
        desde = datetime.datetime.strptime(args.desde, "%Y-%m-%d %H:%M").timestamp() if args.desde else None
        comparar(args.jsons, desde)


if __name__ == "__main__":
    main()
