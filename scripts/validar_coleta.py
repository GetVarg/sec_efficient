"""Revisão dos dados coletados da v3 ANTES do treino: critérios objetivos, veredito APROVADO/REPROVADO.

Os critérios foram fixados antes de olhar os dados (docs/PLANO_ESTABILIZACAO_AMOSTRAS.md, seção 10):

  C1 completude   ≥ 98% dos cenários de treino com 00 + A0 + AD r0..r(N−1)
  C2 duplicatas   nenhum run em mais de uma máquina (entraria duas vezes no treino)
  C3 split        treino, validação e teste sem interseção; nenhum run de cenário fora do split
  C4 sonda        ≤ 2% das janelas sem nenhuma resposta da sonda
  C5 ritmo        ≤ 5% das janelas com o ritmo estourado (> 50 ms de atraso)
  C6 captura      ≤ 2% das janelas sem nenhum pacote capturado
  C7 legível      todo run abre e dá recompensa finita (sem NaN/inf)
  C8 política     ≥ 99% dos runs AD com o modo da mixture registrado
  C9 ataque       mediana do custo do ataque no treino, ΣSLA(00) − ΣSLA(A0), ≥ 0,306
                  (o ruído mediano de repetir o A0, medido nos gêmeos da v3)

Também lista os runs que fogem do esperado, para olhar um a um. Sai com código 1 se algum
critério falhar (o treino só é disparado com os dados aprovados).

Uso (na BOOK, com as pastas das outras máquinas copiadas):
    PYTHONPATH="$PWD" .venv/bin/python scripts/validar_coleta.py runs_v3 ~/espelho_v3/mint35/runs_v3 \\
        ~/espelho_v3/pc4/runs_v3 --split configs/split_v3.json --reps 3
"""
import argparse
import collections
import json
import math
import re
import statistics
import sys
from pathlib import Path

RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r(?P<rep>\d+)$")
RUIDO_GEMEOS = 0.306      # mediana de |ruído A0| dos gêmeos da v3 (monitor, 1/1 02h41)
LIMITES = dict(completude=0.98, sonda=0.02, ritmo=0.05, captura=0.02, politica=0.99, ataque=RUIDO_GEMEOS)


def _n_sonda(stats):
    """Nº de amostras da sonda numa estatística de grupo (procura 'n' em qualquer nível)."""
    if isinstance(stats, dict):
        if isinstance(stats.get("n"), (int, float)):
            return stats["n"]
        return sum(_n_sonda(v) for v in stats.values() if isinstance(v, dict))
    return 0


def ler_run(pronto):
    """Janelas de um run (qualidade) e a soma do SLA do episódio."""
    from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run
    meta, rows = load_run(pronto)
    jan = []
    for r in rows:
        res = r.get("resources") or {}
        proc = res.get("processamento") or {}
        perc = (r.get("observation") or {}).get("sla_percentiles") or {}
        jan.append(dict(
            sem_sonda=bool(perc) and all(_n_sonda(v) == 0 for v in perc.values()),
            atraso=res.get("cadence_late_s"),
            carga=(res["load1"] / res["cpus"]) if res.get("load1") is not None and res.get("cpus") else None,
            pacotes=proc.get("pacotes"),
            antecedencia=res.get("action_lead_s"),
            modo=res.get("policy_mode"),
        ))
    termos = episode_rewards(meta["scenario"], rows, RewardConfig(lam_op=0.15, rollback_bonus=0.05))
    return jan, sum(termos["sla"]), all(math.isfinite(x) for x in termos["reward"])


def validar(roots, split=None, reps=3):
    """Devolve (texto do relatório, aprovado?)."""
    runs = collections.defaultdict(dict)          # sid -> {(variante, rep): [(raiz, pronto)]}
    for raiz in map(Path, roots):
        for pronto in raiz.glob("w*/*/pronto"):
            m = RUN.match(pronto.parent.name)
            if m:
                runs[m["sid"]].setdefault((m["variant"], int(m["rep"])), []).append((str(raiz), pronto))
    conj, listas = {}, {}
    if split:
        dados = json.loads(Path(split).read_text())
        for nome in ("train", "val", "test"):
            listas[nome] = set(dados.get(nome, []))
            for s in listas[nome]:
                conj[s] = nome
    esperado = [("00", 0), ("A0", 0)] + [("AD", r) for r in range(reps)]
    L, crit = [], []

    def criterio(nome, ok, detalhe):
        crit.append(ok)
        L.append(f"   {'OK    ' if ok else 'FALHOU'} {nome:<11} {detalhe}")

    # ---- completude e split
    por_conj = collections.defaultdict(lambda: [0, 0])
    incompletos = []
    for sid, rs in runs.items():
        c = conj.get(sid, "fora do split")
        completo = all(k in rs for k in esperado)
        por_conj[c][0 if completo else 1] += 1
        if not completo:
            incompletos.append((sid, c, sorted(f"{v}r{r}" for v, r in rs)))
    dup = [(sid, k, [r for r, _ in v]) for sid, rs in runs.items() for k, v in rs.items() if len(v) > 1]

    # ---- qualidade de cada run
    jan_por_run, q = collections.Counter(), collections.Counter()
    antecedencias, estranhos, sla = [], [], {}
    total_jan = n_ad = ad_com_modo = ilegiveis = 0
    for sid, rs in runs.items():
        for (v, r), lst in rs.items():
            for raiz, pronto in lst:
                try:
                    jan, soma, finito = ler_run(pronto)
                except (OSError, ValueError, KeyError, ZeroDivisionError) as e:
                    ilegiveis += 1
                    estranhos.append(f"{pronto.parent.name}: ilegível ({e})")
                    continue
                if not finito:
                    ilegiveis += 1
                    estranhos.append(f"{pronto.parent.name}: recompensa NaN/inf")
                sla.setdefault(sid, {})[(v, r)] = soma
                jan_por_run[len(jan)] += 1
                total_jan += len(jan)
                q["sem_sonda"] += sum(j["sem_sonda"] for j in jan)
                q["ritmo"] += sum((j["atraso"] or 0) > 0.05 for j in jan)
                q["cpu"] += sum((j["carga"] or 0) > 1 for j in jan)
                q["sem_pacote"] += sum(j["pacotes"] == 0 for j in jan)
                if v == "AD":
                    n_ad += 1
                    ad_com_modo += any(j["modo"] for j in jan)
                    antecedencias += [j["antecedencia"] for j in jan if j["antecedencia"] is not None]
                ruins = sum(j["sem_sonda"] for j in jan)
                if ruins >= 2:
                    estranhos.append(f"{pronto.parent.name} ({Path(raiz).parent.name}): "
                                     f"{ruins} janelas sem resposta da sonda")
    custo = {sid: s[("00", 0)] - s[("A0", 0)] for sid, s in sla.items()
             if ("00", 0) in s and ("A0", 0) in s and conj.get(sid, "train") == "train"}

    # ---- relatório
    L.append("DADOS")
    for c in ("train", "val", "test", "fora do split"):
        if c in por_conj:
            alvo = f" de {len(listas[c])}" if c in listas else ""
            L.append(f"   {c:<14} {por_conj[c][0]:>4} cenários completos{alvo} | {por_conj[c][1]:>3} incompletos")
    L.append(f"   {sum(jan_por_run.values())} runs, {total_jan} janelas; janelas por run: {dict(sorted(jan_por_run.items()))}")
    pct = lambda k: q[k] / max(total_jan, 1)
    L.append(f"   CPU disputada (só informativo): {pct('cpu'):.1%} das janelas")
    if antecedencias:
        L.append(f"   tempo da ação antes da janela (AD): mediana {statistics.median(antecedencias):.1f} s, "
                 f"mínimo {min(antecedencias):.1f} s")
    if custo:
        vals = sorted(custo.values())
        L.append(f"   custo do ataque no treino: mediana {statistics.median(vals):.3f}, "
                 f"{sum(x > RUIDO_GEMEOS for x in vals) / len(vals):.0%} dos cenários acima do ruído ({RUIDO_GEMEOS})")

    L.append("CRITÉRIOS (fixados antes de ver os dados)")
    if listas:
        n_tr = len(listas["train"])
        criterio("C1 completo", por_conj["train"][0] >= LIMITES["completude"] * n_tr,
                 f"{por_conj['train'][0]}/{n_tr} cenários de treino completos (mínimo {LIMITES['completude']:.0%})")
    criterio("C2 duplicata", not dup, f"{len(dup)} runs em mais de uma máquina")
    if listas:
        inter = (listas["train"] & listas["val"]) | (listas["train"] & listas["test"]) | (listas["val"] & listas["test"])
        fora = por_conj["fora do split"][0] + por_conj["fora do split"][1]
        criterio("C3 split", not inter and not fora, f"{len(inter)} cenários em dois conjuntos, {fora} fora do split")
    criterio("C4 sonda", pct("sem_sonda") <= LIMITES["sonda"], f"{pct('sem_sonda'):.2%} das janelas sem resposta (máx 2%)")
    criterio("C5 ritmo", pct("ritmo") <= LIMITES["ritmo"], f"{pct('ritmo'):.2%} das janelas atrasadas (máx 5%)")
    criterio("C6 captura", pct("sem_pacote") <= LIMITES["captura"], f"{pct('sem_pacote'):.2%} das janelas sem pacote (máx 2%)")
    criterio("C7 legível", ilegiveis == 0, f"{ilegiveis} runs ilegíveis ou com recompensa inválida")
    criterio("C8 política", n_ad and ad_com_modo / n_ad >= LIMITES["politica"],
             f"{ad_com_modo}/{n_ad} runs AD com o modo da mixture registrado")
    med = statistics.median(custo.values()) if custo else float("nan")
    criterio("C9 ataque", bool(custo) and med >= LIMITES["ataque"],
             f"custo mediano do ataque {med:.3f} (mínimo {LIMITES['ataque']}, o ruído dos gêmeos)")

    aprovado = all(crit)
    if incompletos or dup or estranhos:
        L.append("PARA OLHAR")
        for sid, c, tem in incompletos[:8]:
            L.append(f"   incompleto: {sid} ({c}) tem {', '.join(tem)}")
        for sid, k, rs in dup[:5]:
            L.append(f"   duplicado: {sid} {k[0]}r{k[1]} em {rs}")
        for e in estranhos[:8]:
            L.append(f"   {e}")
    L.append(f"VEREDITO DOS DADOS: {'APROVADO — pode treinar' if aprovado else 'REPROVADO — não treine antes de resolver o que FALHOU'}")
    return "\n".join(L), aprovado


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--split", default=None)
    ap.add_argument("--reps", type=int, default=3)
    args = ap.parse_args(argv)
    texto, aprovado = validar(args.roots, args.split, args.reps)
    print(texto)
    sys.exit(0 if aprovado else 1)


if __name__ == "__main__":
    main()
