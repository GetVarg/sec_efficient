"""De onde vem o ruído? Decompõe a diferença entre "gêmeos" usando o que cada run já grava.

Gêmeos = o A0 de um cenário e um run AD do MESMO cenário, rep 0 (mesma semente), em que a
política não fez nenhuma ação — na prática, o A0 rodado de novo. Se a simulação fosse estável,
os dois dariam o mesmo SLA. Para cada par, o script mede a diferença de SLA (|ΔSLA|) e confere,
janela a janela, o que mudou entre os dois:

  1. ALVO do ataque: nos perfis SC/SV o atacante escolhe o grupo pela utilização medida na
     janela anterior (TargetSelector); os gêmeos atacaram os mesmos grupos?
  2. TEMPO ENTRE JANELAS: `processing_s` (Snort + leitura da captura) — o ataque segue rodando
     nesse intervalo sem ser medido; quanto ele variou entre os gêmeos?
  3. SONDA: janelas em que um grupo ficou sem nenhuma resposta (n=0 → latência 2,0 s) e
     o mínimo de amostras por janela; os gêmeos diferem nisso?
  4. MÁQUINA e PERFIL de ataque.

Saída: |ΔSLA| dos gêmeos separado por cada fator e a fração do ruído total (Σ ΔSLA²) que cai em
cada grupo. Um fator que concentra o ruído é a causa a atacar primeiro.

Uso:
    PYTHONPATH="$PWD" python scripts/diagnostico_ruido.py ~/val_junto/book ~/val_junto/mint35 ~/val_junto/pc4
"""
import argparse
import collections
import csv
import json
import statistics
from pathlib import Path

from coord_seg_sla.learning.reward import episode_rewards
from scripts.comparar_pareado import CFG, _parse


def _json(v):
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return v


def ler(pasta):
    """(manifesto, linhas completas) — inclui ground_truth, processing_s e a máquina."""
    pasta = Path(pasta)
    meta = json.loads((pasta / "manifest.json").read_text(encoding="utf8"))
    with (pasta / "steps.csv").open(encoding="utf8", newline="") as f:
        linhas = [{k: _json(v) for k, v in row.items()} for row in csv.DictReader(f)]
    return meta, linhas


def _float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def resumo_run(meta, linhas):
    vitimas = [tuple(sorted((r.get("ground_truth") or {}).get("victim") or [])) for r in linhas]
    proc = [_float(r.get("processing_s")) for r in linhas]
    vazias, minimo = 0, None
    for r in linhas:
        for stats in ((r.get("observation") or {}).get("sla_percentiles") or {}).values():
            n = ((stats or {}).get("latency_s") or {}).get("n") or 0
            vazias += n == 0
            minimo = n if minimo is None else min(minimo, n)
    acoes = [((r.get("action") or {}).get("action_type") or "NOTHING").partition(":")[0] for r in linhas[1:]]
    return dict(vitimas=vitimas, proc=proc, vazias=vazias, min_n=minimo,
                maquina=linhas[0].get("machine") if linhas else None,
                parado=all(a == "NOTHING" for a in acoes))


def pares(roots):
    """Gêmeos: [(sid, pasta_A0, pasta_run_sem_ação_rep0)]."""
    a0, ads = {}, collections.defaultdict(list)
    for root in map(Path, roots):
        for pronto in sorted(root.glob("**/pronto")):
            info = _parse(pronto.parent.name)
            if not info:
                continue
            sid, variant, nome, rep = info
            if variant == "A0" and nome == "nothing":
                a0[sid] = pronto
            elif variant == "AD" and rep == "r0":
                ads[sid].append(pronto)
    return [(sid, a0[sid], p) for sid, lst in ads.items() if sid in a0 for p in lst]


def analisar(roots):
    out = []
    for sid, pa0, pad in pares(roots):
        meta_a0, la0 = ler(pa0)
        meta_ad, lad = ler(pad)
        ra0, rad = resumo_run(meta_a0, la0), resumo_run(meta_ad, lad)
        if not rad["parado"] or len(la0) != len(lad):
            continue
        cen = meta_a0["scenario"]
        cvt = lambda ls: [dict(action=r["action"], observation=r["observation"], resources=r["resources"]) for r in ls]
        s_ad, s_a0 = episode_rewards(cen, cvt(lad), CFG)["sla"], episode_rewards(cen, cvt(la0), CFG)["sla"]
        d = sum(s_ad) - sum(s_a0)
        # diferença janela a janela, com a fase (antes/durante/depois do ataque) de cada janela
        fases = [((r.get("resources") or {}).get("phase") or "?") for r in la0[1:]]
        por_janela = list(zip(fases, [a - b for a, b in zip(s_ad, s_a0)]))
        jan_alvo = sum(a != b for a, b in zip(ra0["vitimas"], rad["vitimas"]))
        dproc = [abs(a - b) for a, b in zip(ra0["proc"], rad["proc"]) if a is not None and b is not None]
        out.append(dict(
            sid=sid, d=d, por_janela=por_janela, alvo_diferente=jan_alvo > 0, janelas_alvo=jan_alvo,
            dproc_total=sum(dproc) if dproc else None,
            proc_total=sum(p for p in ra0["proc"] if p is not None),
            dvazias=abs(ra0["vazias"] - rad["vazias"]), vazias=ra0["vazias"] + rad["vazias"],
            min_n=min(x for x in (ra0["min_n"], rad["min_n"]) if x is not None) if (ra0["min_n"] is not None or rad["min_n"] is not None) else None,
            maquina=ra0["maquina"], perfil=(cen.get("attack") or {}).get("profile"),
            tipo=(cen.get("strata") or {}).get("attack_type"),
        ))
    return out


def _spearman(x, y):
    def ranks(v):
        ordem = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for pos, i in enumerate(ordem):
            r[i] = pos
        return r
    if len(x) < 3:
        return float("nan")
    rx, ry = ranks(x), ranks(y)
    mx, my = statistics.mean(rx), statistics.mean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return num / den if den else float("nan")


def grupo(rotulo, sel, total_sq):
    if not sel:
        print(f"  {rotulo:44s} n=0")
        return
    ad = [abs(p["d"]) for p in sel]
    sq = sum(p["d"] ** 2 for p in sel)
    print(f"  {rotulo:44s} n={len(sel):<3d} |ΔSLA| mediana={statistics.median(ad):.3f}  "
          f"média={statistics.mean(ad):.3f}  → {sq / total_sq:5.1%} do ruído total")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("roots", nargs="+")
    args = ap.parse_args()
    ps = analisar(args.roots)
    if not ps:
        raise SystemExit("nenhum par de gêmeos (A0 × run sem ação, rep 0)")
    total = sum(p["d"] ** 2 for p in ps) or 1.0
    print(f"{len(ps)} pares de gêmeos (A0 × run sem ação, mesma semente) | "
          f"|ΔSLA| mediana={statistics.median(abs(p['d']) for p in ps):.3f}  dp={statistics.pstdev(p['d'] for p in ps):.3f}\n")

    print("1) ALVO DO ATAQUE — os gêmeos atacaram os mesmos grupos em todas as janelas?")
    grupo("mesmo alvo em todas as janelas", [p for p in ps if not p["alvo_diferente"]], total)
    grupo("alvo diferente em ≥1 janela", [p for p in ps if p["alvo_diferente"]], total)
    for perfil in sorted({p["perfil"] for p in ps if p["perfil"]}):
        sel = [p for p in ps if p["perfil"] == perfil]
        grupo(f"perfil {perfil} ({sum(p['alvo_diferente'] for p in sel)} com alvo diferente)", sel, total)

    print("\n2) TEMPO ENTRE JANELAS (processing_s) — quanto variou entre os gêmeos?")
    com = [p for p in ps if p["dproc_total"] is not None]
    if com:
        med = statistics.median(p["dproc_total"] for p in com)
        print(f"  diferença total de processamento entre gêmeos: mediana={med:.2f} s "
              f"(processamento total do A0: mediana={statistics.median(p['proc_total'] for p in com):.1f} s)")
        grupo(f"diferença ≤ mediana ({med:.2f} s)", [p for p in com if p["dproc_total"] <= med], total)
        grupo(f"diferença > mediana", [p for p in com if p["dproc_total"] > med], total)
        print(f"  correlação (Spearman) |ΔSLA| × diferença de processamento: "
              f"{_spearman([abs(p['d']) for p in com], [p['dproc_total'] for p in com]):+.2f}")

    print("\n3) SONDA — janelas em que um grupo ficou sem resposta (latência vira 2,0 s)")
    grupo("nenhuma janela vazia nos dois", [p for p in ps if p["vazias"] == 0], total)
    grupo("há janela vazia, mesmo nº nos dois", [p for p in ps if p["vazias"] > 0 and p["dvazias"] == 0], total)
    grupo("nº de janelas vazias diferente", [p for p in ps if p["dvazias"] > 0], total)
    mins = [p["min_n"] for p in ps if p["min_n"] is not None]
    if mins:
        print(f"  menor nº de respostas num grupo/janela: mediana={statistics.median(mins)}  "
              f"(pares com mínimo ≤ 2: {sum(m <= 2 for m in mins)}/{len(mins)})")

    print("\n4) FASE — o ruído já existe ANTES do ataque, ou só aparece DURANTE?")
    jan = collections.defaultdict(list)
    for p in ps:
        for fase, dj in p["por_janela"]:
            jan[fase].append(dj)
    tot_j = sum(dj ** 2 for v in jan.values() for dj in v) or 1.0
    for fase in ["antes", "durante", "depois"] + sorted(set(jan) - {"antes", "durante", "depois"}):
        v = jan.get(fase, [])
        if v:
            print(f"  {fase:8s} {len(v):4d} janelas | |Δ| por janela: mediana={statistics.median(abs(x) for x in v):.3f}  "
                  f"média={statistics.mean(abs(x) for x in v):.3f} | {sum(x ** 2 for x in v) / tot_j:5.1%} do ruído")
    print("  (antes do ataque não há ataque: diferença ali é ruído da emulação/medição; "
          "se o ruído só aparece durante, é o comportamento do serviço sob ataque)")

    print("\n5) MÁQUINA")
    for maq in sorted({str(p["maquina"]) for p in ps}):
        grupo(maq[:40], [p for p in ps if str(p["maquina"]) == maq], total)

    print("\nLeitura: um grupo com poucos pares e grande fatia do ruído aponta a causa principal.")


if __name__ == "__main__":
    main()
