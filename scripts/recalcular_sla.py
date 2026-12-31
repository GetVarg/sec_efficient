"""Recalcula o SLA dos runs JÁ COLETADOS com regras mais estáveis e mede o ruído de cada regra.

Sem rodar simulação: cada janela de cada run guarda, por grupo, as estatísticas das sondas
(`observation.sla_percentiles`: n, média, p50, p95, p99 de latência e jitter) e a perda
(`kpi[27]`). Daqui dá para refazer o SLA com outra regra — para o 00, o A0 e os AD ao mesmo
tempo (a mesma régua para todos) — e repetir a medida de ruído do `ruido.py`.

Regras (a primeira reproduz exatamente o que está gravado — serve de checagem):
  atual         p95 por janela; janela sem amostra = latência 2,0 s (violação grave)
  p50           mediana em vez de p95; janela vazia como hoje
  p50_perda     mediana; janela vazia NÃO vira 2,0 s — a requisição que falhou já entra na perda
  media_perda   média; idem
  p50_perda_k2  p50_perda suavizado nas 2 últimas janelas (média ponderada por n)
  p50_perda_k3  idem, 3 janelas

Para cada regra, os limites de SLA são recalibrados como no coletor: base = mediana, nas janelas
do 00 do cenário, do valor medido com a MESMA regra; limite = base × o fator da classe já
sorteado para aquele grupo (fator = limite antigo / base antiga, guardados no manifesto).

Saída por regra:
  * ruído dos gêmeos: dp do ΔSLA entre o A0 e os runs sem nenhuma ação (mesma semente);
  * dispersão dos runs que agiram e a razão ruído/efeito (a mesma do ruido.py);
  * sinal do ataque: mediana, por cenário, do custo de SLA do A0 em relação ao 00;
  * SNR = sinal / ruído dos gêmeos (independe da escala da regra) — quanto maior, melhor.

Uso:
    PYTHONPATH="$PWD" python scripts/recalcular_sla.py ~/val_junto/book ~/val_junto/mint35 ~/val_junto/pc4
"""
import argparse
import collections
import copy
import statistics
from pathlib import Path

from coord_seg_sla.learning.reward import episode_rewards, load_run
from scripts.comparar_pareado import CFG, _parse

REGRAS = {
    "atual": dict(stat="p95", vazia="2s", k=1),
    "p50": dict(stat="p50", vazia="2s", k=1),
    "p50_perda": dict(stat="p50", vazia="perda", k=1),
    "media_perda": dict(stat="mean", vazia="perda", k=1),
    "p50_perda_k2": dict(stat="p50", vazia="perda", k=2),
    "p50_perda_k3": dict(stat="p50", vazia="perda", k=3),
}
LOSS_COL = 27
METRICAS = ("latency_s", "jitter_s")


# ---------- regra de medição ----------
def _estatistica(stats, metrica, stat):
    s = stats.get(metrica) or {}
    n = s.get("n") or 0
    chave = "mean" if stat == "mean" else stat
    valor = s.get(chave)
    return (valor, n) if n and valor is not None else (None, 0)


def valores(rows, grupo, metrica, regra):
    """Valor medido por janela (lista), segundo a regra. None = janela vazia sem penalidade."""
    brutos = [_estatistica(r["observation"].get("sla_percentiles", {}).get(grupo, {}), metrica, regra["stat"])
              for r in rows]
    out = []
    for t in range(len(brutos)):
        janela = [b for b in brutos[max(0, t - regra["k"] + 1):t + 1] if b[1] > 0]
        if janela:
            total = sum(n for _, n in janela)
            out.append(sum(v * n for v, n in janela) / total)
        elif regra["vazia"] == "2s":
            out.append(2.0 if metrica == "latency_s" else 0.0)
        else:
            out.append(None)
    return out


def recalibrar(cenario, rows_00, regra):
    """Novos limites por grupo: base (mediana no 00, com a regra) × fator já sorteado."""
    classes = copy.deepcopy(cenario["classes"])
    base_antiga = cenario.get("baselines", {})
    for g in sorted(classes):
        for m in METRICAS:
            chave = f"tolerable_{m}"
            antiga = (base_antiga.get(g) or {}).get(m)
            medidos = [v for v in valores(rows_00, g, m, regra) if v is not None]
            if not antiga or not medidos:
                continue                      # sem base: mantém o limite antigo
            fator = classes[g][chave] / antiga
            classes[g][chave] = statistics.median(medidos) * fator
    return classes


def aplicar(cenario, rows, classes, regra):
    """Cópia das linhas com as margens de SLA refeitas pela regra; devolve (cenário, linhas)."""
    nomes = sorted(classes)
    por_grupo = {g: {m: valores(rows, g, m, regra) for m in METRICAS} for g in nomes}
    novas = []
    for t, r in enumerate(rows):
        obs = dict(r["observation"])
        sla = [list(linha) for linha in obs["sla"]]
        for i, g in enumerate(nomes):
            lim = classes[g]
            margens = []
            for m in METRICAS:
                v = por_grupo[g][m][t]
                margens.append(lim[f"tolerable_{m}"] - (0.0 if v is None else v))
            margens.append(lim["tolerable_loss"] - obs["kpi"][i][LOSS_COL])
            sla[i][1:4] = margens
        obs["sla"] = sla
        novas.append(dict(r, observation=obs))
    return dict(cenario, classes=classes), novas


# ---------- leitura ----------
def carregar(roots):
    """{sid: {"00": pasta, "A0": pasta, "AD": [(nome, rep, pasta)]}}"""
    cen = collections.defaultdict(lambda: {"00": None, "A0": None, "AD": []})
    for root in map(Path, roots):
        for pronto in sorted(root.glob("**/pronto")):
            info = _parse(pronto.parent.name)
            if not info:
                continue
            sid, variant, nome, rep = info
            if variant == "00" and rep == "r0":
                cen[sid]["00"] = pronto
            elif variant == "A0" and nome == "nothing":
                cen[sid]["A0"] = pronto
            elif variant == "AD":
                cen[sid]["AD"].append((nome, int(rep.lstrip("r")), pronto))
    return {s: c for s, c in cen.items() if c["00"] and c["A0"] and c["AD"]}


def _sla_total(cenario, rows):
    return sum(episode_rewards(cenario, rows, CFG)["sla"])


def avaliar(cenarios, cache, regra):
    gemeos, agiram, sinais = [], [], []
    for sid, c in cenarios.items():
        meta0, rows0 = cache[c["00"]]
        meta_a0, rows_a0 = cache[c["A0"]]
        classes = recalibrar(meta_a0["scenario"], rows0, regra)
        cen_a0, a0 = aplicar(meta_a0["scenario"], rows_a0, classes, regra)
        _, l00 = aplicar(meta0["scenario"], rows0, classes, regra)
        sla_a0 = _sla_total(cen_a0, a0)
        sinais.append(_sla_total(cen_a0, l00) - sla_a0)       # quanto o ataque custa em SLA
        for nome, rep, pasta in c["AD"]:
            meta, rows = cache[pasta]
            cen_ad, ad = aplicar(meta["scenario"], rows, classes, regra)
            d = _sla_total(cen_ad, ad) - sla_a0
            parado = all(r["action"]["action_type"].partition(":")[0] == "NOTHING" for r in rows[1:])
            if parado and rep == 0:
                gemeos.append(d)
            elif not parado:
                agiram.append(d)
    return gemeos, agiram, sinais


def checar_atual(cenarios, cache, limite=1e-6):
    """A regra 'atual' tem que reproduzir as margens gravadas."""
    pior = 0.0
    for c in list(cenarios.values())[:10]:
        meta0, rows0 = cache[c["00"]]
        meta, rows = cache[c["A0"]]
        classes = recalibrar(meta["scenario"], rows0, REGRAS["atual"])
        _, novas = aplicar(meta["scenario"], rows, classes, REGRAS["atual"])
        for a, b in zip(rows, novas):
            for la, lb in zip(a["observation"]["sla"], b["observation"]["sla"]):
                for x, y in zip(la[1:4], lb[1:4]):
                    if x is not None and y is not None:
                        pior = max(pior, abs(x - y))
    return pior


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--regras", nargs="*", default=list(REGRAS))
    args = ap.parse_args()

    cenarios = carregar(args.roots)
    if not cenarios:
        raise SystemExit("nenhum cenário com 00, A0 e AD")
    cache = {}
    for c in cenarios.values():
        for pasta in [c["00"], c["A0"]] + [p for _, _, p in c["AD"]]:
            if pasta not in cache:
                cache[pasta] = load_run(pasta)
    amostra = cache[next(iter(cenarios.values()))["A0"]][1][0]["observation"]
    if not amostra.get("sla_percentiles"):
        raise SystemExit("os runs não têm 'sla_percentiles' gravado — o recálculo não é possível com estes dados")

    pior = checar_atual(cenarios, cache)
    print(f"{len(cenarios)} cenários | {len(cache)} runs lidos | regra 'atual' reproduz o gravado: "
          f"{'SIM' if pior < 1e-6 else f'NÃO (dif. máx. {pior:.2e})'}\n")
    print(f"{'regra':14s} {'gêmeos n':>8s} {'ruído dp':>9s} {'agiram dp':>10s} {'razão':>6s} "
          f"{'sinal ataque':>13s} {'SNR':>6s}")
    for nome in args.regras:
        gemeos, agiram, sinais = avaliar(cenarios, cache, REGRAS[nome])
        ruido = statistics.pstdev(gemeos) if len(gemeos) > 1 else float("nan")
        efeito = statistics.pstdev(agiram) if len(agiram) > 1 else float("nan")
        sinal = statistics.median(sinais)
        print(f"{nome:14s} {len(gemeos):8d} {ruido:9.3f} {efeito:10.3f} {ruido / efeito:6.2f} "
              f"{sinal:13.3f} {sinal / ruido:6.2f}")
    print("\nrazão = ruído/efeito (menor é melhor; hoje ~0,7) | SNR = sinal do ataque / ruído (maior é melhor)")


if __name__ == "__main__":
    main()
