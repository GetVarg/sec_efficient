"""Teste da fórmula do SLA: a duração "violou ou não" (C_dur binário) causa os saltos entre gêmeos?

Hipótese: com tolerância zero, um grupo que passa 1 ms do limite conta como violado INTEIRO; perto
do limite, dois runs idênticos pulam de "ok" para "violado" e o dano da janela salta ~0,1–0,25. Isso
explicaria o padrão medido (mediana da diferença por janela ≈ 0, média alta). Este script recalcula o
SLA de runs JÁ COLETADOS com versões da fórmula — a magnitude não muda — e compara:

    V0  atual: C_dur binário (u > 0), peso 0,5
    V1  C_dur suave, τ = 0,10 (cada grupo conta min(1, u/τ)), peso 0,5
    V2  C_dur suave, τ = 0,25, peso 0,5
    V3  C_dur binário, peso 0,25
    V4  C_dur suave, τ = 0,25, peso 0,25

Parte 1 — QUAL FÓRMULA (gêmeos da validação: A0 × run que não agiu, mesma semente, + o 00):
    SNR = sinal do ataque (média de 00 − A0) / ruído dos gêmeos (dp); IC bootstrap por cenário da
    razão SNR(Vk)/SNR(V0); "saltos" = fração do ruído por janela que cai nos 10% maiores saltos;
    validade = correlação de Spearman entre os danos do ataque por cenário em Vk e em V0.
    Regra (fixada antes): escolher a de maior SNR que tenha SNR ≥ 1,5× V0 com IC inferior > 1,
    Spearman ≥ 0,8 e menos saltos que V0. Senão, fica a V0.

Parte 2 — COMBINAÇÃO (gêmeos do piloto): com a V0 e com a fórmula escolhida, refaz o relatório do
    piloto para 'trafego' e 'estavel' contra a 'continua' (critérios C1–C5).

Uso (na BOOK):
    PYTHONPATH="$PWD" .venv/bin/python scripts/testar_metrica.py \\
        --validacao ~/val_junto/book ~/val_junto/mint35 ~/val_junto/pc4 \\
        --piloto runs_piloto ~/piloto_espelho/mint35 ~/piloto_espelho/pc4
"""
import argparse
import collections
import json
import random
import statistics
from pathlib import Path

from coord_seg_sla.learning.reward import RewardConfig, episode_rewards
from scripts.diagnostico_ruido import ler, pares

BASE_KW = dict(lam_op=0.15, rollback_bonus=0.05)
VERSOES = {
    "V0": RewardConfig(**BASE_KW),
    "V1": RewardConfig(**BASE_KW, dur_soft=0.10),
    "V2": RewardConfig(**BASE_KW, dur_soft=0.25),
    "V3": RewardConfig(**BASE_KW, w_dur=0.25),
    "V4": RewardConfig(**BASE_KW, w_dur=0.25, dur_soft=0.25),
}
DESCRICAO = {
    "V0": "atual (binário, peso 0,5)",
    "V1": "suave τ=0,10, peso 0,5",
    "V2": "suave τ=0,25, peso 0,5",
    "V3": "binário, peso 0,25",
    "V4": "suave τ=0,25, peso 0,25",
}
REGRA = dict(snr_min=1.5, spearman_min=0.8)


def _linhas(rows):
    return [dict(action=r["action"], observation=r["observation"], resources=r["resources"]) for r in rows]


def _sla(cen, rows, cfg):
    return episode_rewards(cen, _linhas(rows), cfg)["sla"]


def carregar_validacao(roots):
    """Por cenário: o A0, o 00 e os runs sem ação (rep 0) — já lidos uma vez."""
    a00 = {}
    for root in map(Path, roots):
        for pronto in root.glob("**/*-00-nothing-r0/pronto"):
            a00[pronto.parent.name.split("-")[0]] = pronto
    cen = {}
    for sid, pa0, pad in pares(roots):
        if sid not in a00:
            continue
        meta_ad, lad = ler(pad)
        acoes = [((r.get("action") or {}).get("action_type") or "NOTHING").partition(":")[0] for r in lad[1:]]
        if any(a != "NOTHING" for a in acoes):
            continue
        if sid not in cen:
            meta_a0, la0 = ler(pa0)
            _, l00 = ler(a00[sid])
            cen[sid] = dict(cen=meta_a0["scenario"], a0=la0, c00=l00, gemeos=[])
        if len(lad) == len(cen[sid]["a0"]):
            cen[sid]["gemeos"].append(lad)
    return {s: c for s, c in cen.items() if c["gemeos"]}


def medir(dados, cfg):
    """Por cenário: diferenças dos gêmeos (episódio e por janela) e o sinal do ataque."""
    out = {}
    for sid, c in dados.items():
        a0 = _sla(c["cen"], c["a0"], cfg)
        difs, jan = [], []
        for g in c["gemeos"]:
            s = _sla(c["cen"], g, cfg)
            difs.append(sum(s) - sum(a0))
            jan += [abs(x - y) for x, y in zip(s, a0)]
        out[sid] = dict(difs=difs, jan=jan, sinal=sum(_sla(c["cen"], c["c00"], cfg)) - sum(a0))
    return out


def snr(med, sids):
    """Sinal médio do ataque ÷ ruído dos gêmeos. Média (e não mediana): ~1/4 dos cenários têm sinal 0
    (o ataque não estraga nada mensurável) e a mediana pode cair em 0 numa reamostragem."""
    difs = [d for s in sids for d in med[s]["difs"]]
    ruido = statistics.pstdev(difs) if len(difs) > 1 else float("nan")
    sinal = statistics.mean(med[s]["sinal"] for s in sids)
    return sinal / ruido if ruido else float("nan")


def _div(a, b):
    return a / b if b and b == b and a == a else float("nan")


def saltos(med):
    """Diferença média por janela entre gêmeos, relativa ao sinal do ataque (sem escala: compara fórmulas)."""
    v = [x for m in med.values() for x in m["jan"]]
    sinal = statistics.mean(m["sinal"] for m in med.values())
    return statistics.mean(v) / sinal if v and sinal > 0 else float("nan")


def spearman(x, y):
    def rk(v):
        o = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for pos, i in enumerate(o):
            r[i] = pos
        return r
    if len(x) < 3:
        return float("nan")
    rx, ry = rk(x), rk(y)
    mx, my = statistics.mean(rx), statistics.mean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return num / den if den else float("nan")


def parte1(dados, reps=2000, seed=0):
    sids = sorted(dados)
    meds = {v: medir(dados, cfg) for v, cfg in VERSOES.items()}
    base = snr(meds["V0"], sids)
    rng = random.Random(seed)
    amostras = [[rng.choice(sids) for _ in sids] for _ in range(reps)]
    linhas, resultado = [], {}
    sinal0 = [meds["V0"][s]["sinal"] for s in sids]
    for v in VERSOES:
        val = snr(meds[v], sids)
        razoes = sorted(r for r in (_div(snr(meds[v], a), snr(meds["V0"], a)) for a in amostras) if r == r)
        ic = (razoes[int(0.025 * len(razoes))], razoes[int(0.975 * len(razoes)) - 1]) if razoes else (float("nan"),) * 2
        sp = spearman(sinal0, [meds[v][s]["sinal"] for s in sids])
        resultado[v] = dict(snr=val, razao=_div(val, base), ic=ic, spearman=sp,
                            saltos=saltos(meds[v]),
                            ruido=statistics.pstdev([d for s in sids for d in meds[v][s]["difs"]]),
                            sinal=statistics.mean(meds[v][s]["sinal"] for s in sids))
    return resultado, len(sids), sum(len(dados[s]["gemeos"]) for s in sids)


def escolher(res):
    s0 = res["V0"]["saltos"]
    aptas = [v for v, r in res.items() if v != "V0" and r["razao"] >= REGRA["snr_min"] and r["ic"][0] > 1.0
             and r["spearman"] >= REGRA["spearman_min"] and r["saltos"] < s0]
    return max(aptas, key=lambda v: res[v]["snr"]) if aptas else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--validacao", nargs="+", required=True)
    ap.add_argument("--piloto", nargs="*", default=[])
    ap.add_argument("--saida", default="teste_metrica.md")
    args = ap.parse_args(argv)
    out = []
    p = out.append

    dados = carregar_validacao(args.validacao)
    if len(dados) < 5:
        raise SystemExit(f"poucos cenários com gêmeos e 00 na validação ({len(dados)})")
    res, n_cen, n_pares = parte1(dados)
    p("# Teste da fórmula do SLA (duração binária × suave)\n")
    p(f"## Parte 1 — qual fórmula ({n_cen} cenários, {n_pares} pares de gêmeos da validação)\n")
    p("| versão | fórmula da duração | ruído gêmeos (dp) | sinal do ataque | SNR | SNR/V0 (IC95%) | saltos (Δ janela ÷ sinal) | Spearman c/ V0 |")
    p("|---|---|---|---|---|---|---|---|")
    for v, r in res.items():
        p(f"| {v} | {DESCRICAO[v]} | {r['ruido']:.3f} | {r['sinal']:.3f} | {r['snr']:.2f} | "
          f"{r['razao']:.2f} [{r['ic'][0]:.2f}, {r['ic'][1]:.2f}] | {r['saltos']:.3f} | {r['spearman']:.2f} |")
    escolhida = escolher(res)
    p(f"\nRegra: maior SNR entre as que têm SNR ≥ {REGRA['snr_min']}× V0 com IC inferior > 1, "
      f"Spearman ≥ {REGRA['spearman_min']} e menos saltos que a V0.")
    p(f"\n**Escolhida: {escolhida or 'nenhuma — fica a V0 (o ruído não vem do limite da duração)'}**"
      + (f" ({DESCRICAO[escolhida]})" if escolhida else ""))

    if args.piloto:
        import scripts.relatorio_piloto as rp
        p("\n## Parte 2 — combinação das configs de rede (gêmeos do piloto)")
        original = rp.CFG
        try:
            for v in ["V0"] + ([escolhida] if escolhida else []):
                rp.CFG = VERSOES[v]
                medidas, dur = rp.carregar(args.piloto)
                for nova in ("trafego", "estavel"):
                    if not medidas.get(nova):
                        continue
                    rel = rp.gerar(medidas, dur, nova=nova)
                    p(f"\n### Fórmula {v} — '{nova}' contra a 'continua'\n")
                    p(rp.resumir(rel.linhas))
        finally:
            rp.CFG = original
    texto = "\n".join(out)
    print(texto)
    Path(args.saida).write_text(texto + "\n", encoding="utf8")
    print(f"\n(gravado em {args.saida})")


if __name__ == "__main__":
    main()
