"""Acompanhamento da coleta v3: progresso por máquina e ruído dos gêmeos de controle.

A coleta v3 (config 'trafego') roda, em ~5% dos cenários sorteados pelo id, um segundo 00 e um
segundo A0 idênticos (gêmeos de controle, em `runs_v3_gemeos`). A diferença entre o run principal
e o gêmeo mede o ruído da medição DURANTE a coleta, com as máquinas carregadas como estão — é o
alarme de que 2 simulações por máquina estão atrapalhando.

Duas etapas:
  medir   — roda em cada máquina (lê só as pastas locais) e imprime um JSON pequeno;
  juntar  — roda na BOOK com os JSONs das três máquinas (+ status da fila) e imprime a tabela.

Uso (o `ver_coleta` do ~/.bashrc da BOOK faz tudo):
    .venv/bin/python -m scripts.monitor_coleta medir --maquina book > /tmp/coleta_book.json
    .venv/bin/python -m scripts.monitor_coleta juntar /tmp/coleta_*.json --fila /tmp/fila_v3.json
"""
import argparse
import json
import re
import socket
import statistics
import sys
import time
from pathlib import Path

RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r(?P<rep>\d+)$")

# Referência: piloto de gêmeos com a config 'trafego' (8 cenários, 1 simulação por máquina).
# dp do ruído do episódio (B − A) e |Δ| médio por janela do A0 por fase.
REF = dict(a0=0.529, c00=0.352, durante=0.092, depois=0.105, mediana_a0=0.452)
ANTIGA_A0 = 0.665          # mesma medida com a config ANTIGA ('atual'), no piloto, 1 simulação por vez
MIN_GEMEOS = 6             # abaixo disso só mostra, não julga


# ---------------------------------------------------------------- medir (em cada máquina)
def _prontos(raiz):
    """{(sid, variante, rep): pasta pronto/} dos runs terminados em <raiz>/w*/."""
    out = {}
    for pronto in Path(raiz).glob("w*/*/pronto"):
        m = RUN.match(pronto.parent.name)
        if m:
            out[(m["sid"], m["variant"], int(m["rep"]))] = pronto
    return out


def _sla_e_fases(cenario, pasta):
    from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run
    _, rows = load_run(pasta)
    sla = episode_rewards(cenario, rows, RewardConfig(lam_op=0.15, rollback_bonus=0.05))["sla"]
    fases = [(r.get("resources") or {}).get("phase") or "?" for r in rows[1:]]
    return sla, fases


def _condicoes(pasta):
    """Carga média por núcleo e atraso médio do ritmo nas janelas de um run (None se não gravado)."""
    from coord_seg_sla.learning.reward import load_run
    _, rows = load_run(pasta)
    res = [r.get("resources") or {} for r in rows]
    carga = [x["load1"] / x["cpus"] for x in res if x.get("load1") is not None and x.get("cpus")]
    atraso = [float(x["cadence_late_s"]) for x in res if x.get("cadence_late_s") is not None]
    return (statistics.mean(carga) if carga else None, statistics.mean(atraso) if atraso else None)


def medir(raiz_principal, raiz_gemeos, reps=3, agora=None):
    agora = agora or time.time()
    runs = _prontos(raiz_principal)
    sids = {s for s, _, _ in runs}
    completos = [s for s in sids if (s, "00", 0) in runs and (s, "A0", 0) in runs
                 and all((s, "AD", r) in runs for r in range(reps))]
    fim = sorted(runs[(s, "AD", reps - 1)].stat().st_mtime for s in completos)
    gemeos = []
    runs_g = _prontos(raiz_gemeos)
    for (sid, variante, rep), pasta_g in sorted(runs_g.items()):
        if variante != "A0" or (sid, "A0", 0) not in runs or (sid, "00", 0) not in runs \
                or (sid, "00", 0) not in runs_g:
            continue
        cen = json.loads((runs[(sid, "A0", 0)] / "manifest.json").read_text())["scenario"]
        a0a, fases = _sla_e_fases(cen, runs[(sid, "A0", 0)])          # limites do run principal nos quatro
        a0b, _ = _sla_e_fases(cen, pasta_g)
        c0a, _ = _sla_e_fases(cen, runs[(sid, "00", 0)])
        c0b, _ = _sla_e_fases(cen, runs_g[(sid, "00", 0)])
        if len(a0a) != len(a0b) or len(c0a) != len(c0b):
            continue
        st = cen.get("strata") or {}
        cond = [_condicoes(runs[(sid, "A0", 0)]), _condicoes(pasta_g)]
        cargas = [c[0] for c in cond if c[0] is not None]
        atrasos = [c[1] for c in cond if c[1] is not None]
        por_fase = {}
        for f, x, y in zip(fases, a0a, a0b):
            por_fase.setdefault(f, []).append(abs(x - y))
        gemeos.append(dict(sid=sid, tipo=st.get("attack_type"), perfil=st.get("profile"),
                           hosts=len(cen.get("topology") or {}), tamanho=st.get("size"),
                           ruido_a0=sum(a0b) - sum(a0a), ruido_00=sum(c0b) - sum(c0a),
                           sinal=sum(c0a) - sum(a0a),
                           carga=max(cargas) if cargas else None, atraso=max(atrasos) if atrasos else None,
                           fases={f: statistics.mean(v) for f, v in por_fase.items()},
                           t=pasta_g.stat().st_mtime))
    # carga da CPU nas janelas medidas (runs das últimas 3 h): carga/núcleos e fração de janelas com carga > núcleos
    from coord_seg_sla.learning.reward import load_run
    razoes, atrasos = [], []
    for pasta in runs.values():
        if pasta.stat().st_mtime < agora - 3 * 3600:
            continue
        try:
            _, rows = load_run(pasta)
        except (OSError, ValueError):
            continue
        for r in rows:
            res = r.get("resources") or {}
            if res.get("load1") is not None and res.get("cpus"):
                razoes.append(res["load1"] / res["cpus"])
            if res.get("cadence_late_s") is not None:       # só nas configs com ritmo fixo
                atrasos.append(float(res["cadence_late_s"]))
        # ritmo: cenários completos na janela das últimas 3 h — ou desde o primeiro run, se a coleta é mais nova
    primeiro = min([p.stat().st_mtime for p in runs.values()] or [agora])
    janela_h = min(3.0, (agora - primeiro) / 3600)
    descartados = sum(1 for r in (raiz_principal, raiz_gemeos)
                      for _ in Path(r).parent.glob(f"{Path(r).name}_descartados_cpu/*"))
    return dict(cenarios_completos=len(completos), cenarios_iniciados=len(sids), runs=len(runs),
                janela_h=round(janela_h, 2), refeitos_cpu=descartados,
                ritmo_estourado=round(sum(a > 0.05 for a in atrasos) / len(atrasos), 2) if atrasos else None,
                carga=round(statistics.mean(razoes), 2) if razoes else None,
                sobrecarga=round(sum(x > 1 for x in razoes) / len(razoes), 2) if razoes else None,
                por_hora=sum(t >= agora - janela_h * 3600 for t in fim) / janela_h if janela_h >= 0.5 else None,
                ultimo_min=round((agora - max([p.stat().st_mtime for p in runs.values()] or [agora])) / 60, 1),
                gemeos=gemeos)


# ---------------------------------------------------------------- juntar (na BOOK)
def _dp(v):
    return statistics.pstdev(v) if len(v) > 1 else float("nan")


def _fase(gemeos, nome):
    v = [g["fases"][nome] for g in gemeos if nome in g["fases"]]
    return statistics.mean(v) if v else float("nan")


def _fmt(v, f):
    return "-" if v is None else format(v, f)


def _postos(v):
    ordem = sorted(range(len(v)), key=lambda i: v[i])
    r = [0.0] * len(v)
    i = 0
    while i < len(v):
        j = i
        while j + 1 < len(v) and v[ordem[j + 1]] == v[ordem[i]]:
            j += 1
        for k in range(i, j + 1):
            r[ordem[k]] = (i + j) / 2
        i = j + 1
    return r


def spearman(x, y):
    if len(x) < 3:
        return float("nan")
    rx, ry = _postos(x), _postos(y)
    mx, my = statistics.mean(rx), statistics.mean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return num / den if den else float("nan")


def causas(gemeos, minimo=8):
    """O que acompanha os pares mais diferentes? Correlação de postos de |ruído A0| com a carga da CPU, o
    atraso do ritmo e o tamanho da topologia. Correlação ≠ causa, mas separa o que importa do que não."""
    linhas = []
    for nome, chave in (("carga da CPU", "carga"), ("atraso do ritmo", "atraso"), ("nº de hosts", "hosts")):
        pares = [(abs(g["ruido_a0"]), g[chave]) for g in gemeos if g.get(chave) is not None]
        if len(pares) >= minimo:
            r = spearman([a for a, _ in pares], [b for _, b in pares])
            leitura = "forte" if abs(r) >= 0.5 else "moderada" if abs(r) >= 0.3 else "fraca/nenhuma"
            linhas.append(f"  |ruído A0| × {nome:<16} ρ = {r:+.2f} ({leitura}; n={len(pares)})")
    if linhas:
        linhas.insert(0, "  O QUE ACOMPANHA O RUÍDO (correlação de postos com |ruído A0| por par):")
    return linhas


def julgar(gemeos):
    """'OK' | 'ATENÇÃO' | 'ALERTA' | 'POUCOS' pela MEDIANA de |ruído do A0| frente à do piloto.

    A mediana não é puxada por um ou dois pares fora da curva (o dp é: com 15 pares, um par de 1,2 muda
    tudo). O dp continua no relatório como segunda leitura."""
    if len(gemeos) < MIN_GEMEOS:
        return "POUCOS"
    med = statistics.median(abs(g["ruido_a0"]) for g in gemeos)
    if med > 1.5 * REF["mediana_a0"]:
        return "ALERTA"
    if med > 1.15 * REF["mediana_a0"]:
        return "ATENÇÃO"
    return "OK"


# Regra de paralelismo da v4 (PLANO §14, fixada antes): por máquina, nas primeiras ~2 h, se a mediana de
# |ruído A0| dos gêmeos passar de 1,15 × o da v3 (0,306) ou o ritmo passar de 5% das janelas atrasadas, a
# máquina volta para 1 simulação.
RUIDO_V3, FATOR_V4, RITMO_V4 = 0.306, 1.15, 0.05


def regra_v4(medidas):
    """Linhas com o veredito da regra de paralelismo da v4, máquina a máquina."""
    L = [f"REGRA DA v4 (volta para 1 simulação se mediana |ruído A0| > {FATOR_V4 * RUIDO_V3:.3f} "
         f"ou ritmo > {RITMO_V4:.0%}):"]
    for nome, m in sorted(medidas.items()):
        g = m.get("gemeos") or []
        med = statistics.median(abs(x["ruido_a0"]) for x in g) if g else None
        ritmo = m.get("ritmo_estourado")
        falha = [f"ruído {med:.3f}" for _ in [0] if med is not None and med > FATOR_V4 * RUIDO_V3]
        falha += [f"ritmo {ritmo:.0%}" for _ in [0] if ritmo is not None and ritmo > RITMO_V4]
        estado = ("VOLTAR PARA 1 SIMULAÇÃO (" + ", ".join(falha) + ")" if falha
                  else ("ainda sem gêmeos — espere" if med is None else "OK, pode manter"))
        L.append(f"  {nome:<22} gêmeos {len(g):>2} | mediana |ruído A0| "
                 f"{'—' if med is None else f'{med:.3f}'} | ritmo {'—' if ritmo is None else f'{ritmo:.0%}'} → {estado}")
    return L


CONSELHO = {
    "POUCOS": f"ainda poucos gêmeos (precisa de {MIN_GEMEOS}) — só acompanhe",
    "OK": "ruído típico no nível do piloto (ou abaixo)",
    "ATENÇÃO": "ruído típico um pouco acima do piloto — acompanhe",
    "ALERTA": "ruído típico 1,5× o do piloto — veja --detalhe e as causas (carga, atraso do ritmo, tamanho)",
}


def tabela(medidas, fila=None, total=500, detalhe=False):
    linhas = []
    por_maq = (fila or {}).get("por_maquina") or {}
    linhas.append(f"{'máquina':<8} {'completos':>9} {'iniciados':>9} {'/hora':>6} {'último run':>11} "
                  f"{'na fila':>8} {'gêmeos':>6} {'dp A0':>6} {'dp 00':>6} {'carga/núcleo':>12} {'jan>100%':>8} {'refeitos':>8} {'ritmo>5s':>8}")
    todos = []
    soma_c = soma_h = 0
    for nome, m in sorted(medidas.items()):
        g = m["gemeos"]
        todos += g
        soma_c += m["cenarios_completos"]
        soma_h += m["por_hora"] or 0.0
        fila_m = por_maq.get(nome) or {}
        ritmo = f"{m['por_hora']:.1f}" if m.get("por_hora") is not None else "cedo"
        linhas.append(f"{nome:<8} {m['cenarios_completos']:>9} {m['cenarios_iniciados']:>9} {ritmo:>6} "
                      f"{str(m['ultimo_min']) + ' min':>11} {fila_m.get('done', '-')!s:>8} {len(g):>6} "
                      f"{_dp([x['ruido_a0'] for x in g]):>6.3f} {_dp([x['ruido_00'] for x in g]):>6.3f} "
                      f"{_fmt(m.get('carga'), '.2f'):>12} {_fmt(m.get('sobrecarga'), '.0%'):>8} "
                      f"{m.get('refeitos_cpu', 0):>8} {_fmt(m.get('ritmo_estourado'), '.0%'):>8}")
    linhas.append(f"{'TOTAL':<8} {soma_c:>9} {'':>9} {soma_h:>6.1f}")
    if fila:
        t = fila.get("total") or {}
        linhas.append("fila v3: " + ", ".join(f"{k}={v}" for k, v in sorted(t.items())))
        total = sum(v for k, v in t.items() if k != "fora") or total   # 'fora': fora do split em coleta
        falta = total - t.get("done", 0)
        janela = max((m.get("janela_h") or 0) for m in medidas.values()) if medidas else 0
        if janela < 0.5 or soma_h <= 0:
            linhas.append(f"faltam {falta} cenários — cedo demais para estimar o tempo (precisa de ≥ 30 min de coleta)")
        else:
            aviso = "" if janela >= 3 and soma_c >= 10 else " (estimativa grosseira: pouca coleta ainda)"
            linhas.append(f"faltam {falta} cenários — no ritmo das últimas {janela:.1f} h, ~{falta / soma_h:.0f} h"
                          f" (~{falta / soma_h / 24:.1f} dias){aviso}")
    linhas.append("")
    linhas.append(f"RUÍDO DOS GÊMEOS DE CONTROLE (n={len(todos)})      agora   piloto  config antiga no piloto")
    linhas.append(f"  dp ruído A0 (episódio)                    {_dp([g['ruido_a0'] for g in todos]):6.3f}   "
                  f"{REF['a0']:.3f}   {ANTIGA_A0:.3f}")
    linhas.append(f"  dp ruído 00 (episódio)                    {_dp([g['ruido_00'] for g in todos]):6.3f}   "
                  f"{REF['c00']:.3f}")
    linhas.append(f"  |Δ| por janela durante o ataque           {_fase(todos, 'durante'):6.3f}   {REF['durante']:.3f}")
    linhas.append(f"  |Δ| por janela depois do ataque           {_fase(todos, 'depois'):6.3f}   {REF['depois']:.3f}")
    if todos:   # robusto a um par fora da curva (o dp é puxado por um único par muito diferente)
        linhas.append(f"  mediana de |ruído A0| (robusta)           {statistics.median(abs(g['ruido_a0']) for g in todos):6.3f}   0.452")
    sinais = [g["sinal"] for g in todos]
    if sinais:
        linhas.append(f"  sinal do ataque (00 − A0), mediana        {statistics.median(sinais):6.3f}")
    if detalhe:
        linhas.append("  cada gêmeo (ruído = gêmeo − principal; o ruído do A0 acima de ~1 é um par muito diferente):")
        for nome, m in sorted(medidas.items()):
            for g in m["gemeos"]:
                linhas.append(f"    {nome:<7} {g['sid']:<14} {str(g['tipo']):<7} {str(g['perfil']):<4} "
                              f"{str(g.get('hosts', '?')):>3} hosts "
                              f"ruído 00 {g['ruido_00']:+.3f}  ruído A0 {g['ruido_a0']:+.3f}  sinal {g['sinal']:+.3f}"
                              f"  carga {_fmt(g.get('carga'), '.2f')}  atraso {_fmt(g.get('atraso'), '.1f')}s")
    linhas += causas(todos)
    veredito = julgar(todos)
    linhas.append(f"VEREDITO: {veredito} — {CONSELHO[veredito]}")
    for nome, m in sorted(medidas.items()):
        if (m.get("ritmo_estourado") or 0) >= 0.10:
            linhas.append(f"  {nome}: ritmo fixo estourado em {m['ritmo_estourado']:.0%} das janelas (limite: < 10%)"
                          " — pela regra fixada, subir a folga (processing_budget_s) para 3 s")
    for nome, m in sorted(medidas.items()):
        if (m.get("sobrecarga") or 0) > 0.10:
            linhas.append(f"  {nome}: CPU disputada em {m['sobrecarga']:.0%} das janelas medidas (carga > núcleos)"
                          " — medição sujeita a ruído; reduza as simulações paralelas")
    for nome, m in sorted(medidas.items()):
        v = julgar(m["gemeos"])
        if v in ("ATENÇÃO", "ALERTA"):
            linhas.append(f"  {nome}: {v} sozinha (dp A0 {_dp([x['ruido_a0'] for x in m['gemeos']]):.3f})")
    return "\n".join(linhas)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("medir")
    a.add_argument("--raiz", type=Path, default=Path("runs_v3"))
    a.add_argument("--gemeos", type=Path, default=None, help="padrão: <raiz>_gemeos")
    a.add_argument("--maquina", default=socket.gethostname())
    a.add_argument("--repeticoes", type=int, default=int((Path("coleta_v3.reps").read_text().strip()
                                                         if Path("coleta_v3.reps").exists() else 3)))
    b = sub.add_parser("juntar")
    b.add_argument("jsons", nargs="+", type=Path)
    b.add_argument("--fila", type=Path, default=None, help="saída de `queue_v2 status --dir queue_v3`")
    b.add_argument("--total", type=int, default=500)
    b.add_argument("--detalhe", action="store_true", help="lista cada par de gêmeos")
    b.add_argument("--desde", default=None,
                   help="só gêmeos terminados a partir de 'AAAA-MM-DD HH:MM' (p.ex. depois de uma mudança)")
    b.add_argument("--regra-v4", action="store_true", help="acrescenta o veredito da regra de paralelismo da v4")
    args = p.parse_args(argv)
    if args.cmd == "medir":
        gem = args.gemeos or args.raiz.parent / f"{args.raiz.name}_gemeos"
        out = medir(args.raiz, gem, args.repeticoes)
        out["maquina"] = args.maquina
        json.dump(out, sys.stdout)
        print()
        return
    medidas = {}
    for caminho in args.jsons:
        try:
            m = json.loads(caminho.read_text())
            medidas[m["maquina"]] = m
        except (OSError, ValueError, KeyError) as erro:
            print(f"aviso: não li {caminho} ({erro}) — máquina inacessível?")
    fila = None
    if args.fila:
        try:
            fila = json.loads(args.fila.read_text())
        except (OSError, ValueError):
            print("aviso: status da fila ilegível")
    if args.desde:
        import datetime
        t0 = datetime.datetime.strptime(args.desde, "%Y-%m-%d %H:%M").timestamp()
        for m in medidas.values():
            m["gemeos"] = [g for g in m["gemeos"] if g.get("t", 0) >= t0]
        print(f"(gêmeos só a partir de {args.desde})")
    print(tabela(medidas, fila, args.total, args.detalhe))
    if args.regra_v4:
        print()
        print("\n".join(regra_v4(medidas)))


if __name__ == "__main__":
    main()
