"""Relatório de decisão do piloto de estabilização: dá para coletar os 500 com a config 'estavel'?

Lê os gêmeos do piloto (`runs_piloto/<config>/{A,B}/w*/<id>-{00,A0}-nothing-r0`) de uma ou mais
máquinas e responde, com critérios FIXADOS ANTES de ver os dados e PASSA/FALHA automático:

  1. REPRODUTIBILIDADE — o mesmo experimento repetido (gêmeos, mesma semente) dá o mesmo SLA?
     Ruído do 00 (sem ataque) e do A0 (com ataque), por janela e por fase, com IC bootstrap
     pareado por cenário (com ~10 cenários, só o número não basta).
  2. SENSIBILIDADE — a medição continua enxergando o ataque (00 × A0)? Estabilidade não pode
     vir de "cegar" a medição.
  3. FIDELIDADE — as correções mudaram o cenário? Latência e utilização de base no 00 frente à
     config original, amostras por janela, janelas vazias, ritmo fixo cumprido.
  4. VIABILIDADE — tempo real por run, horas para os 500 e quantos cenários de teste seriam
     necessários para enxergar o efeito de uma defesa com o ruído que sobrou.

Veredito: VAI (todos os critérios passam com IC), AMPLIAR O PILOTO (estimativas passam mas o IC
ainda cruza o limite — rodar mais 10 cenários) ou NÃO VAI.

Uso (na BOOK, depois de juntar as máquinas):
    PYTHONPATH="$PWD" .venv/bin/python scripts/relatorio_piloto.py runs_piloto ~/piloto_junto/mint35 ~/piloto_junto/pc4
Grava também `relatorio_piloto.md`.
"""
import argparse
import collections
import json
import random
import statistics
from pathlib import Path

from coord_seg_sla.learning.reward import RewardConfig, episode_rewards
from scripts.diagnostico_ruido import ler
from scripts.piloto_gemeos import coletar

CFG = RewardConfig(lam_op=0.15, rollback_bonus=0.05)
BASE, NOVA, ORIGINAL = "continua", "estavel", "atual"

# ------------------------------------------------------------------ critérios (fixados antes)
LIMITES = dict(
    ruido00_razao=0.5,      # C1: ruído dos gêmeos do 00 na 'estavel' ≤ 50% do da 'continua'
    depois_razao=0.6,       # C2: |Δ| por janela depois do ataque ≤ 60% do da 'continua'
    nao_piora=1.2,          # C3: antes/durante do ataque não pioram mais que 20%
    sinal_min=0.7,          # C4: sinal do ataque (00 − A0) ≥ 70% do da 'continua'
    fidelidade=0.30,        # C5: latência/utilização de base do 00 a ±30% da config original
    vazias_max=0.05,        # C5: < 5% de grupo×janela sem nenhuma resposta da sonda
    atraso_max=0.10,        # C6: ritmo fixo estourado em < 10% das janelas
    ep_alvo=0.07,           # C7: incerteza-alvo da média na avaliação (detecta efeitos ~0,15)
)


# ------------------------------------------------------------------ leitura
def _linhas(rows):
    return [dict(action=r["action"], observation=r["observation"], resources=r["resources"]) for r in rows]


def _sla(cen, rows):
    return episode_rewards(cen, _linhas(rows), CFG)["sla"]


def _fidelidade(rows):
    lat, util, n, vazias, total = [], [], [], 0, 0
    for r in rows:
        obs = r.get("observation") or {}
        pct = obs.get("sla_percentiles") or {}
        for i, g in enumerate(sorted(pct)):
            s = (pct[g] or {}).get("latency_s") or {}
            total += 1
            k = s.get("n") or 0
            n.append(k)
            vazias += k == 0
            if s.get("p50") is not None:
                lat.append(float(s["p50"]))
            kpi = obs.get("kpi") or []
            if i < len(kpi) and len(kpi[i]) > 12:
                util.append(float(kpi[i][12]))
    return dict(lat=lat, util=util, n=n, vazias=vazias, total=total)


def carregar(roots):
    """{config: [medidas por cenário]} + {config: [durações de run (s)]}."""
    dados = coletar(roots)
    medidas, duracoes = {}, collections.defaultdict(list)
    for config, por_sid in dados.items():
        lista = []
        for sid, p in sorted(por_sid.items()):
            if not all(k in p for k in (("A", "00"), ("A", "A0"), ("B", "00"), ("B", "A0"))):
                continue
            runs = {k: ler(v) for k, v in p.items() if k in (("A", "00"), ("A", "A0"), ("B", "00"), ("B", "A0"))}
            cen = runs[("A", "A0")][0]["scenario"]
            a0a, a0b = _sla(cen, runs[("A", "A0")][1]), _sla(cen, runs[("B", "A0")][1])
            c0a, c0b = _sla(cen, runs[("A", "00")][1]), _sla(cen, runs[("B", "00")][1])
            if len(a0a) != len(a0b) or len(c0a) != len(c0b):
                continue
            fases = [((r.get("resources") or {}).get("phase") or "?") for r in runs[("A", "A0")][1][1:]]
            atrasos = [((r.get("resources") or {}).get("cadence_late_s")) for v in runs.values() for r in v[1]]
            st = cen.get("strata") or {}
            lista.append(dict(
                sid=sid, tipo=st.get("attack_type"), tamanho=st.get("size"), perfil=st.get("profile"),
                maquina=str((runs[("A", "A0")][1][0] or {}).get("machine")),
                ruido_00=sum(c0b) - sum(c0a), ruido_a0=sum(a0b) - sum(a0a), sinal=sum(c0a) - sum(a0a),
                jan_a0=list(zip(fases, [abs(x - y) for x, y in zip(a0a, a0b)])),
                jan_00=[abs(x - y) for x, y in zip(c0a, c0b)],
                fid=_fidelidade(runs[("A", "00")][1]),
                atrasos=[a for a in atrasos if a is not None],
            ))
        medidas[config] = lista
    # duração real: intervalo entre runs consecutivos da mesma máquina (ignora pausas > 15 min)
    todos = collections.defaultdict(list)       # (raiz da máquina) -> [(mtime, config)]
    for config, por_sid in dados.items():
        for p in por_sid.values():
            for pasta in p.values():
                todos[pasta.parents[4]].append((pasta.stat().st_mtime, config))
    for eventos in todos.values():
        eventos.sort()
        for (t0, _), (t1, config) in zip(eventos, eventos[1:]):
            if 0 < t1 - t0 < 900:
                duracoes[config].append(t1 - t0)
    return medidas, duracoes


# ------------------------------------------------------------------ estatística
def _dp(v):
    return statistics.pstdev(v) if len(v) > 1 else float("nan")


def _media_fase(m, fase):
    v = [d for r in m for f, d in r["jan_a0"] if f == fase]
    return statistics.mean(v) if v else float("nan")


def razao_ic(base, nova, estat, reps=2000, seed=0):
    """Razão estat(nova)/estat(base) nos MESMOS cenários, com IC 95% bootstrap pareado por cenário."""
    comuns = sorted({r["sid"] for r in base} & {r["sid"] for r in nova})
    if len(comuns) < 3:
        return float("nan"), (float("nan"), float("nan")), len(comuns)
    b = {r["sid"]: r for r in base}
    n = {r["sid"]: r for r in nova}
    pt = _razao(estat, [b[s] for s in comuns], [n[s] for s in comuns])
    rng = random.Random(seed)
    amostras = []
    for _ in range(reps):
        sel = [rng.choice(comuns) for _ in comuns]
        v = _razao(estat, [b[s] for s in sel], [n[s] for s in sel])
        if v == v:
            amostras.append(v)
    amostras.sort()
    if not amostras:
        return pt, (float("nan"), float("nan")), len(comuns)
    return pt, (amostras[int(0.025 * len(amostras))], amostras[int(0.975 * len(amostras)) - 1]), len(comuns)


def _razao(estat, mb, mn):
    db, dn = estat(mb), estat(mn)
    return dn / db if db and db == db and dn == dn else float("nan")


# ------------------------------------------------------------------ relatório
class Relatorio:
    def __init__(self):
        self.linhas, self.criterios = [], []

    def p(self, texto=""):
        self.linhas.append(texto)

    def criterio(self, cod, nome, valor, ic, limite, passa_pt, passa_ic, detalhe=""):
        """passa_pt=None quando não há dado para medir (não conta como falha, mas impede o VAI)."""
        if passa_pt is None:
            estado = "SEM DADO"
        else:
            estado = "PASSA" if passa_pt and passa_ic else ("NO LIMITE" if passa_pt else "FALHA")
        self.criterios.append((cod, estado))
        ic_txt = f" IC95% [{ic[0]:.2f}, {ic[1]:.2f}]" if ic else ""
        self.p(f"| {cod} | {nome} | {valor}{ic_txt} | {limite} | **{estado}** | {detalhe} |")


def gerar(medidas, duracoes, n_cenarios_500=500, reps_por_cenario=6, maquinas=3, nova="estavel",
          base_cfg=None, modo="melhorar"):
    """modo 'melhorar' (estabilização: a nova precisa reduzir o ruído) ou 'nao_piorar' (mudança de
    velocidade: a nova só não pode piorar o ruído nem apagar o ataque)."""
    global NOVA, BASE
    NOVA = nova
    BASE = base_cfg or "continua"
    R = Relatorio()
    base, nova, orig = medidas.get(BASE, []), medidas.get(NOVA, []), medidas.get(ORIGINAL, [])
    R.p("# Relatório do piloto de estabilização")
    R.p()
    R.p("Cenários completos (4 runs: 00 e A0 em gêmeos): " + ", ".join(
        f"{c}={len(m)}" for c, m in medidas.items() if m) + f". **Config avaliada: '{NOVA}'** (contra a '{BASE}').")
    comuns = sorted({r["sid"] for r in base} & {r["sid"] for r in nova})
    R.p(f"Comparações entre configs usam só os **{len(comuns)} cenários** completos nas duas.")
    if len(comuns) < 3:
        R.p("\n**Poucos cenários completos para decidir.** Deixe o piloto terminar.")
        R.p("\n## 1. Ruído até agora (PRÉVIA — cada config nos cenários que ela já completou; "
            "não são os mesmos cenários, então ainda não dá para comparar)")
        R.p("\n| config | cenários | ruído 00 (dp) | ruído A0 (dp) | Δ por janela 00 | antes | durante | depois |")
        R.p("|---|---|---|---|---|---|---|---|")
        for c in [ORIGINAL, "continua_manha", "continua", "estavel", "trafego", "rapido", "captura"]:
            m = medidas.get(c, [])
            if not m:
                continue
            j00 = [d for r in m for d in r["jan_00"]]
            R.p(f"| {c} | {len(m)} | {_dp([r['ruido_00'] for r in m]):.3f} | {_dp([r['ruido_a0'] for r in m]):.3f} | "
                f"{statistics.mean(j00):.3f} | {_media_fase(m, 'antes'):.3f} | {_media_fase(m, 'durante'):.3f} | "
                f"{_media_fase(m, 'depois'):.3f} |")
        pb, pn = {r["sid"]: r for r in base}, {r["sid"]: r for r in nova}
        if comuns:
            R.p(f"\nCenários já completos nas duas ({BASE} → {NOVA}), |ruído| entre gêmeos:")
            for s in comuns:
                R.p(f"- {s[:8]} {pn[s]['tipo']}/{pn[s]['tamanho']}: 00 {abs(pb[s]['ruido_00']):.2f} → "
                    f"{abs(pn[s]['ruido_00']):.2f} | A0 {abs(pb[s]['ruido_a0']):.2f} → {abs(pn[s]['ruido_a0']):.2f}")
        return R

    # 1. reprodutibilidade
    R.p("\n## 1. Reprodutibilidade (gêmeos)")
    R.p("\nRuído = diferença de SLA do episódio entre os gêmeos (dp entre cenários). Colunas de fase = "
        "diferença média por janela entre os gêmeos do A0.")
    R.p("\n| config | cenários | ruído 00 (dp) | ruído A0 (dp) | Δ por janela 00 | antes | durante | depois |")
    R.p("|---|---|---|---|---|---|---|---|")
    for c in [ORIGINAL, "continua_manha"] + [x for x in ("continua", "estavel", "trafego", "rapido", "captura")
                                              if x not in (NOVA, BASE)] + [BASE, NOVA]:
        m = [r for r in medidas.get(c, []) if r["sid"] in comuns]
        if not m:
            continue
        j00 = [d for r in m for d in r["jan_00"]]
        R.p(f"| {c} | {len(m)} | {_dp([r['ruido_00'] for r in m]):.3f} | {_dp([r['ruido_a0'] for r in m]):.3f} | "
            f"{statistics.mean(j00):.3f} | {_media_fase(m, 'antes'):.3f} | {_media_fase(m, 'durante'):.3f} | "
            f"{_media_fase(m, 'depois'):.3f} |")
    R.p(f"\n### Por cenário (|ruído| entre gêmeos: {BASE} → {NOVA})")
    R.p("\n| cenário | ataque | perfil | rede | máquina | 00 | A0 |")
    R.p("|---|---|---|---|---|---|---|")
    pb, pn = {r["sid"]: r for r in base}, {r["sid"]: r for r in nova}
    for s in comuns:
        b, n = pb[s], pn[s]
        R.p(f"| {s[:8]} | {n['tipo']} | {n['perfil']} | {n['tamanho']} | {n['maquina'][:14]} | "
            f"{abs(b['ruido_00']):.2f} → {abs(n['ruido_00']):.2f} | {abs(b['ruido_a0']):.2f} → {abs(n['ruido_a0']):.2f} |")
    melhores = sum(abs(pn[s]["ruido_00"]) + abs(pn[s]["ruido_a0"]) < abs(pb[s]["ruido_00"]) + abs(pb[s]["ruido_a0"])
                   for s in comuns)
    R.p(f"\nGêmeos mais parecidos na '{NOVA}' em **{melhores}/{len(comuns)}** cenários.")
    if medidas.get("continua_manha"):
        R.p("\n'continua_manha' = a mesma config 'continua' rodada de manhã; a diferença entre ela e a "
            "'continua' (rodada agora, intercalada com a 'estavel') mostra quanto o horário/estado da máquina pesa.")
    for chave, rotulo in (("tamanho", "tamanho da rede"), ("tipo", "tipo de ataque"), ("maquina", "máquina")):
        grupos = collections.defaultdict(list)
        for s in comuns:
            grupos[str(pn[s][chave])[:14]].append(s)
        R.p(f"\nPor {rotulo} (média de |ruído 00| + |ruído A0|, {BASE} → {NOVA}): " + "; ".join(
            f"{g} (n={len(v)}): {statistics.mean(abs(pb[s]['ruido_00']) + abs(pb[s]['ruido_a0']) for s in v):.2f} → "
            f"{statistics.mean(abs(pn[s]['ruido_00']) + abs(pn[s]['ruido_a0']) for s in v):.2f}"
            for g, v in sorted(grupos.items())))

    # 2. sensibilidade
    R.p("\n## 2. Sensibilidade (o ataque continua visível?)")
    for c in (ORIGINAL, BASE, NOVA):
        m = [r for r in medidas.get(c, []) if r["sid"] in comuns]
        if m:
            sinal = statistics.median(r["sinal"] for r in m)
            ruido = _dp([r["ruido_a0"] for r in m])
            R.p(f"- {c}: sinal do ataque (mediana de 00 − A0) = {sinal:.3f}; SNR = {sinal / ruido if ruido else float('inf'):.2f}")

    # 3. fidelidade
    R.p("\n## 3. Fidelidade (as correções mudaram o cenário?)")
    fid = {}
    for c in (ORIGINAL, BASE, NOVA):
        m = [r for r in medidas.get(c, []) if r["sid"] in comuns]
        if not m:
            continue
        lat = [x for r in m for x in r["fid"]["lat"]]
        util = [x for r in m for x in r["fid"]["util"]]
        ns = [x for r in m for x in r["fid"]["n"]]
        vaz = sum(r["fid"]["vazias"] for r in m) / max(1, sum(r["fid"]["total"] for r in m))
        atr = [a for r in m for a in r["atrasos"]]
        fid[c] = dict(lat=statistics.median(lat) if lat else float("nan"),
                      util=statistics.median(util) if util else float("nan"),
                      n=statistics.median(ns) if ns else float("nan"), vazias=vaz,
                      atraso=(sum(a > 0.5 for a in atr) / len(atr)) if atr else None)
        R.p(f"- {c}: 00 latência mediana (p50) = {fid[c]['lat'] * 1000:.0f} ms; utilização mediana = "
            f"{fid[c]['util']:.3f}; respostas da sonda por grupo×janela (mediana) = {fid[c]['n']:.0f}; "
            f"janelas vazias = {vaz:.1%}" + (f"; ritmo estourado (>0,5 s) em {fid[c]['atraso']:.1%} das janelas"
                                             if fid[c]["atraso"] is not None else ""))

    # 4. viabilidade
    R.p("\n## 4. Viabilidade")
    for c in (ORIGINAL, BASE, NOVA):
        if duracoes.get(c):
            R.p(f"- {c}: duração mediana de um run = {statistics.median(duracoes[c]):.0f} s (n={len(duracoes[c])})")
    dur = statistics.median(duracoes[NOVA]) if duracoes.get(NOVA) else None
    sigma_d = _dp([r["ruido_a0"] for r in nova if r["sid"] in comuns])
    if dur:
        horas = n_cenarios_500 * reps_por_cenario * dur / 3600 / maquinas
        R.p(f"- 500 cenários × {reps_por_cenario} runs (00×1, A0×2, AD×3), 1 simulação por máquina, "
            f"{maquinas} máquinas: **~{horas:.0f} h** ({horas / 24:.1f} dias)")
    if sigma_d == sigma_d and sigma_d > 0:
        n_nec = (sigma_d / LIMITES["ep_alvo"]) ** 2
        R.p(f"- Ruído de uma comparação defesa × controle num cenário ≈ {sigma_d:.2f} → para incerteza "
            f"≤ {LIMITES['ep_alvo']} na média: **~{n_nec:.0f} cenários de teste** (1 run por braço)")

    # critérios
    R.p("\n## Critérios (fixados antes do resultado)")
    R.p("\nPASSA = estimativa e intervalo de confiança dentro do limite; NO LIMITE = a estimativa passa mas o "
        "intervalo cruza o limite; SEM DADO = não deu para medir; FALHA = a estimativa não passa.")
    R.p("\n| | critério | valor | limite | resultado | |")
    R.p("|---|---|---|---|---|---|")
    est_00 = lambda m: _dp([r["ruido_00"] for r in m])
    ok = lambda v, cond: None if v != v else cond     # nan → sem dado
    lim1 = LIMITES["nao_piora"] if modo == "nao_piorar" else LIMITES["ruido00_razao"]
    lim2 = LIMITES["nao_piora"] if modo == "nao_piorar" else LIMITES["depois_razao"]
    exige_ic = modo != "nao_piorar"
    pt, ic, _ = razao_ic(base, nova, est_00)
    R.criterio("C1", f"ruído 00: {NOVA} / {BASE}", f"{pt:.2f}", ic, f"≤ {lim1}",
               ok(pt, pt <= lim1), ic[1] < 1.0 or not exige_ic, "IC superior < 1 = melhora real" if exige_ic else "")
    if modo == "nao_piorar":
        pt, ic, _ = razao_ic(base, nova, lambda m: _dp([r["ruido_a0"] for r in m]))
        R.criterio("C1b", f"ruído A0 (episódio): {NOVA} / {BASE}", f"{pt:.2f}", ic, f"≤ {lim1}",
                   ok(pt, pt <= lim1), True)
    pt, ic, _ = razao_ic(base, nova, lambda m: _media_fase(m, "depois"))
    R.criterio("C2", f"Δ por janela depois do ataque: {NOVA} / {BASE}", f"{pt:.2f}", ic,
               f"≤ {lim2}", ok(pt, pt <= lim2), ic[1] < 1.0 or not exige_ic)
    for fase in ("antes", "durante"):
        pt, ic, _ = razao_ic(base, nova, lambda m, f=fase: _media_fase(m, f))
        R.criterio("C3", f"Δ por janela {fase} do ataque: {NOVA} / {BASE}", f"{pt:.2f}", ic,
                   f"≤ {LIMITES['nao_piora']}", ok(pt, pt <= LIMITES["nao_piora"]), True)
    sb = statistics.median(r["sinal"] for r in base if r["sid"] in comuns)
    sn = statistics.median(r["sinal"] for r in nova if r["sid"] in comuns)
    razao_sinal = sn / sb if sb > 0 else float("nan")
    R.criterio("C4", f"sinal do ataque: {NOVA} / {BASE}", f"{razao_sinal:.2f}", None,
               f"≥ {LIMITES['sinal_min']}", ok(razao_sinal, razao_sinal >= LIMITES["sinal_min"]), True,
               "" if sb > 0 else "sinal da 'continua' ≤ 0: sem referência")
    if ORIGINAL in fid and NOVA in fid:
        for k, rot in (("lat", "latência de base do 00"), ("util", "utilização de base do 00")):
            o, n = fid[ORIGINAL][k], fid[NOVA][k]
            desvio = abs(n / o - 1) if o else float("nan")
            R.criterio("C5", f"{rot}: {NOVA} vs atual", f"{desvio:.0%}", None, f"≤ {LIMITES['fidelidade']:.0%}",
                       ok(desvio, desvio <= LIMITES["fidelidade"]), True)
    if NOVA in fid:
        R.criterio("C5", "janelas sem resposta da sonda", f"{fid[NOVA]['vazias']:.1%}", None,
                   f"< {LIMITES['vazias_max']:.0%}", fid[NOVA]["vazias"] < LIMITES["vazias_max"], True)
        atr = fid[NOVA]["atraso"]
        if atr is not None:            # só se aplica a configs com ritmo fixo
            R.criterio("C6", "ritmo fixo estourado", f"{atr:.1%}", None,
                       f"< {LIMITES['atraso_max']:.0%}", atr < LIMITES["atraso_max"], True)
        else:
            R.p(f"| C6 | ritmo fixo | não se aplica ('{NOVA}' não usa ritmo fixo) | | — | |")

    estados = [e for _, e in R.criterios]
    if all(e == "PASSA" for e in estados):
        veredito = f"VAI — coletar os 500 com a config '{NOVA}'"
    elif not any(e == "FALHA" for e in estados):
        veredito = ("AMPLIAR O PILOTO — nada falhou, mas há critério no limite ou sem dado "
                    "(rodar mais 10 cenários antes de decidir)")
    else:
        veredito = "NÃO VAI — algum critério falhou (ver tabela)"
    R.p(f"\n## Veredito: **{veredito}**")
    R.p("\nLimites: com ~10 cenários os intervalos são largos; um critério 'NO LIMITE' pede mais cenários, "
        "não uma conclusão.")
    return R


def resumir(linhas):
    """Versão curta para acompanhar: cabeçalho, tabela de ruído por config, critérios e veredito."""
    out, dentro = [], None
    for bruto in linhas:
        l = bruto.lstrip("\n")
        if l.startswith("# ") or l.startswith("Cenários completos") or l.startswith("Comparações") \
                or "Poucos cenários" in l:
            out.append(l)
        elif l.startswith("## 1."):
            dentro = "ruido"
            out.append("\nRUÍDO ENTRE GÊMEOS (menor = mais estável)" + (" — PRÉVIA, cenários diferentes por config"
                                                                         if "PRÉVIA" in l else ""))
        elif dentro == "ruido" and (l.startswith("- ") or l.startswith("Cenários já completos")):
            out.append(l)
        elif l.startswith("### ") or l.startswith("## 2.") or l.startswith("## 3.") or l.startswith("## 4."):
            dentro = None
        elif l.startswith("## Critérios"):
            dentro = "crit"
            out.append("\nCRITÉRIOS")
        elif "## Veredito" in l:
            out.append(l.replace("## ", "").replace("**", ""))
            dentro = None
        elif dentro == "ruido" and l.startswith("|"):
            out.append(l)
        elif dentro == "crit" and l.startswith("| C"):
            out.append(l)
        elif l.startswith("Gêmeos mais parecidos"):
            out.append(l.replace("**", ""))
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--saida", default="relatorio_piloto.md")
    ap.add_argument("--nova", default="estavel", help="config avaliada (estavel, trafego, rapido, captura)")
    ap.add_argument("--base", default=None, help="config de referência (padrão: continua; para a rapido: trafego)")
    ap.add_argument("--resumo", action="store_true",
                    help="na tela, só a tabela de ruído, os critérios e o veredito (o arquivo sai completo)")
    args = ap.parse_args(argv)
    medidas, duracoes = carregar(args.roots)
    base = args.base or {"rapido": "trafego", "captura": "rapido"}.get(args.nova, "continua")
    rel = gerar(medidas, duracoes, nova=args.nova, base_cfg=base,
                modo="nao_piorar" if args.nova in ("rapido", "captura") else "melhorar")
    texto = "\n".join(rel.linhas)
    print(resumir(rel.linhas) if args.resumo else texto)
    Path(args.saida).write_text(texto + "\n", encoding="utf8")
    print(f"\n(gravado em {args.saida})")


if __name__ == "__main__":
    main()
