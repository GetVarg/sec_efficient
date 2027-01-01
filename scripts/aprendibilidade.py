"""Teste de aprendibilidade: o efeito das AÇÕES no SLA é maior que a instabilidade da medição?

Pergunta: nos dados, a ação escolhida explica o resultado do episódio de um jeito que se repete em
cenários NOVOS? Se nem um modelo simples consegue isso, o Decision Transformer também não vai conseguir
(o rótulo seria ruído). Se consegue, há sinal para aprender.

Unidade: cada run AD comparado ao A0 do mesmo cenário, y = ΣSLA(AD) − ΣSLA(A0) (positivo = a defesa
melhorou). Contexto: tipo de ataque do cenário e rep 0 × rep ≥ 1 (rep ≥ 1 tem outra realização de
tráfego que o A0).

Três números, com critério FIXADO ANTES de ver o resultado:

  1. TETO PELO RUÍDO — quanto da variação de y NÃO é ruído. O ruído vem dos runs AD que não agiram
     (são o A0 de novo) e, se houver, dos gêmeos de controle. teto = 1 − var(ruído)/var(y).
     Nenhum modelo explica mais que isso.
  2. R² DAS AÇÕES FORA DA AMOSTRA — regressão de y nas contagens de cada tipo de ação (por tipo de
     ataque), treinada em 4/5 dos CENÁRIOS e testada no 1/5 restante (nunca o mesmo cenário nos dois
     lados). Mede quanto as ações explicam além do modelo "sem ação". Comparado com o MESMO cálculo
     com as ações embaralhadas entre runs (o que daria por sorte) → p.
  3. GANHO DA REGRA APRENDIDA — em cada fold, para cada tipo de ataque, escolhe no treino a ação
     dominante de melhor y; no teste, mede y dos runs que seguiram a regra − y dos demais, dentro do
     mesmo tipo de ataque (média ponderada entre ataques). Em unidades de SLA e em múltiplos do ruído;
     também contra o embaralhado → p.

Veredito: APRENDÍVEL (R² > 0 e ganho > 0, ambos com p < 0,05), FRACO (só um dos dois) ou NÃO (nenhum).

Padrão: todas as ações dos runs da política escolhida são testadas (o dataset como o DT vê). Use
--politica mixture. Opcional, nos dados que gravam o modo sorteado da mixture (`resources.policy_mode`,
coleta v3): --so-sorteadas testa só as decisões do modo 'random' (as das regras entram como controle).

Uso (na BOOK):
    PYTHONPATH="$PWD" .venv/bin/python scripts/aprendibilidade.py ~/val_junto/* --politica mixture
    PYTHONPATH="$PWD" .venv/bin/python scripts/aprendibilidade.py runs_v3 --gemeos runs_v3_gemeos
    (várias máquinas: as pastas runs_v3 de cada uma como roots e as runs_v3_gemeos depois de --gemeos)
"""
import argparse
import collections
import random
import statistics
from pathlib import Path

import numpy as np

from coord_seg_sla.learning.actions import KINDS
from coord_seg_sla.learning.reward import episode_rewards, load_run
from scripts.comparar_pareado import CFG, _parse

TIPOS = [k for k in KINDS if k != "NOTHING"]
ALFA = 0.05
MIN_GRUPO = 5          # runs mínimos para a regra confiar na média de uma ação num tipo de ataque


# ---------------------------------------------------------------- leitura
def _acoes(rows):
    return [r["action"]["action_type"].partition(":")[0] for r in rows[1:]]


def carregar(roots, politicas=None, cfg=CFG, so_sorteadas=False, reps=None):
    """Lista de runs AD: sid, ataque, rep0, y, contagens por tipo, dominante.

    Lê todas as políticas; `politicas` só marca quais entram na análise (campo `analise`). Os runs
    que não agiram, de qualquer política, servem de medida do ruído (são o A0 rodado de novo)."""
    a0, ads = {}, []
    for root in map(Path, roots):
        for pronto in sorted(root.glob("**/pronto")):
            info = _parse(pronto.parent.name)
            if not info:
                continue
            sid, variante, nome, rep = info
            if variante == "A0" and nome == "nothing":
                a0[(sid, int(rep.lstrip("r")))] = pronto
            elif variante == "AD" and (reps is None or int(rep.lstrip("r")) in reps):
                ads.append((sid, nome, int(rep.lstrip("r")), pronto))
    # cada AD é comparado com o A0 da MESMA repetição (mesma semente de tráfego) quando ele existe;
    # senão, com o A0 da rep 0 (semente diferente: a diferença de tráfego entra no y)
    base, runs = {}, []
    for sid, nome, rep, pasta in ads:
        chave = (sid, rep) if (sid, rep) in a0 else (sid, 0)
        if chave not in a0:
            continue
        if chave not in base:
            meta, rows = load_run(a0[chave])
            cen = meta["scenario"]
            base[chave] = (cen, sum(episode_rewards(cen, rows, cfg)["sla"]))
        cen, sla_a0 = base[chave]
        _, rows = load_run(pasta)
        acoes = _acoes(rows)
        modos = [(r.get("resources") or {}).get("policy_mode") for r in rows[1:]]
        gravado = all(m is not None for m in modos)
        # padrão: TODAS as ações são testadas (o dataset como o DT vê). Opcional (--so-sorteadas, só com o
        # modo gravado): testa só as ações do modo 'random' e usa as das regras como controle.
        filtra = so_sorteadas and gravado
        testadas = collections.Counter(a for a, m in zip(acoes, modos) if a != "NOTHING" and (not filtra or m == "random"))
        controle = collections.Counter(a for a, m in zip(acoes, modos) if a != "NOTHING" and filtra and m != "random")
        todas = collections.Counter(a for a in acoes if a != "NOTHING")
        dom = max(sorted(testadas), key=lambda k: testadas[k]) if testadas else "NOTHING"
        runs.append(dict(sid=sid, politica=nome, rep0=rep == 0, mesma_semente=chave[1] == rep, analise=not politicas or nome in politicas,
                         ataque=str((cen.get("strata") or {}).get("attack_type")),
                         y=sum(episode_rewards(cen, rows, cfg)["sla"]) - sla_a0,
                         cont=[testadas.get(k, 0) for k in TIPOS], controle=[controle.get(k, 0) for k in TIPOS],
                         modo_gravado=gravado, agiu=bool(todas), dominante=dom))
    return runs


def ruido_gemeos(principal, gemeos, cfg=CFG):
    """ΔSLA do A0 gêmeo − A0 principal (mesma semente), com os limites do principal.

    `principal` e `gemeos` podem ser uma raiz ou uma lista de raízes (uma por máquina)."""
    def a0s(raizes):
        out = {}
        for raiz in ([raizes] if isinstance(raizes, (str, Path)) else raizes):
            for pronto in Path(raiz).glob("**/pronto"):
                info = _parse(pronto.parent.name)
                completo = (pronto / "manifest.json").exists() and (pronto / "steps.csv").exists()
                if info and info[1] == "A0" and info[3] == "r0" and completo:
                    out[info[0]] = pronto
        return out
    p, g = a0s(principal), a0s(gemeos)
    difs = []
    for sid in sorted(set(p) & set(g)):
        meta, rows = load_run(p[sid])
        _, rows_g = load_run(g[sid])
        cen = meta["scenario"]
        difs.append(sum(episode_rewards(cen, rows_g, cfg)["sla"]) - sum(episode_rewards(cen, rows, cfg)["sla"]))
    return difs


# ---------------------------------------------------------------- modelo
def _contexto(runs):
    ataques = sorted({r["ataque"] for r in runs})
    return ataques, {a: i for i, a in enumerate(ataques)}


def matrizes(runs, cont=None):
    """X0: só contexto (ataque × rep0); X: contexto + contagens de ação por ataque."""
    ataques, idx = _contexto(runs)
    cont = cont if cont is not None else [r["cont"] for r in runs]
    n, k = len(runs), len(TIPOS)
    usa_controle = any(any(r.get("controle") or ()) for r in runs)
    x0 = np.zeros((n, 2 * len(ataques) + (k * len(ataques) if usa_controle else 0)))
    xa = np.zeros((n, k * len(ataques)))
    for i, r in enumerate(runs):
        a = idx[r["ataque"]]
        x0[i, 2 * a + (0 if r["rep0"] else 1)] = 1.0
        if usa_controle:                       # ações das regras: controle, não testadas
            x0[i, 2 * len(ataques) + k * a:2 * len(ataques) + k * (a + 1)] = r["controle"]
        xa[i, k * a:k * (a + 1)] = cont[i]
    return x0, np.hstack([x0, xa])


def _ajusta(x, y, lam=1.0):
    pen = lam * np.eye(x.shape[1])
    return np.linalg.solve(x.T @ x + pen, x.T @ y)


def folds_por_cenario(runs, k=5, seed=0):
    sids = sorted({r["sid"] for r in runs})
    random.Random(seed).shuffle(sids)
    f = {s: i % k for i, s in enumerate(sids)}
    return np.array([f[r["sid"]] for r in runs])


LAMBDAS = (1.0, 10.0, 100.0, 1000.0)   # encolhimento da ridge; com pouco dado e sem sinal, o grande vence


def _lambda_interno(x, y, grupos, k=4):
    """Escolhe o λ por validação cruzada DENTRO do treino (por cenário): o teste nunca participa."""
    melhor, erro_min = LAMBDAS[0], float("inf")
    ids = sorted(set(grupos))
    fold = {g: i % k for i, g in enumerate(ids)}
    f = np.array([fold[g] for g in grupos])
    for lam in LAMBDAS:
        erro = 0.0
        for i in range(k):
            tr, te = f != i, f == i
            if te.any() and tr.any():
                erro += float(((y[te] - x[te] @ _ajusta(x[tr], y[tr], lam)) ** 2).sum())
        if erro < erro_min:
            melhor, erro_min = lam, erro
    return melhor


def r2_fora(runs, cont=None, k=5, seed=0):
    """R² incremental das ações, fora da amostra: 1 − SSE(contexto+ações)/SSE(contexto)."""
    y = np.array([r["y"] for r in runs])
    x0, x = matrizes(runs, cont)
    f = folds_por_cenario(runs, k, seed)
    grupos = [r["sid"] for r in runs]
    sse0 = sse1 = 0.0
    for i in range(k):
        tr, te = f != i, f == i
        if not te.any() or not tr.any():
            continue
        lam = _lambda_interno(x[tr], y[tr], [g for g, t in zip(grupos, tr) if t])
        sse0 += float(((y[te] - x0[te] @ _ajusta(x0[tr], y[tr])) ** 2).sum())
        sse1 += float(((y[te] - x[te] @ _ajusta(x[tr], y[tr], lam)) ** 2).sum())
    return 1.0 - sse1 / sse0 if sse0 > 0 else float("nan")


def ganho_regra(runs, dominantes=None, k=5, seed=0):
    """y(seguiu a regra) − y(não seguiu), nos folds de teste. Regra: melhor dominante do treino por ataque."""
    dom = dominantes if dominantes is not None else [r["dominante"] for r in runs]
    f = folds_por_cenario(runs, k, seed)
    seg, nao = collections.defaultdict(list), collections.defaultdict(list)
    for i in range(k):
        treino = collections.defaultdict(list)
        for j, r in enumerate(runs):
            if f[j] != i:
                treino[(r["ataque"], dom[j])].append(r["y"])
        melhor = {}
        for (ataque, d), ys in treino.items():
            if len(ys) >= MIN_GRUPO and (ataque not in melhor or statistics.mean(ys) > melhor[ataque][1]):
                melhor[ataque] = (d, statistics.mean(ys))
        for j, r in enumerate(runs):
            if f[j] == i and r["ataque"] in melhor:
                (seg if dom[j] == melhor[r["ataque"]][0] else nao)[r["ataque"]].append(r["y"])
    # diferença dentro de cada tipo de ataque, média ponderada pelo nº de runs (não mistura ataques)
    difs = [(statistics.mean(seg[a]) - statistics.mean(nao[a]), len(seg[a]) + len(nao[a]))
            for a in seg if nao.get(a)]
    n_seg, n_nao = sum(map(len, seg.values())), sum(map(len, nao.values()))
    if not difs:
        return float("nan"), n_seg, n_nao
    return sum(d * w for d, w in difs) / sum(w for _, w in difs), n_seg, n_nao


def embaralhar(runs, rng):
    """Troca as ações entre runs do mesmo tipo de ataque (mantém contexto e y): o que daria por sorte."""
    por = collections.defaultdict(list)
    for j, r in enumerate(runs):
        por[r["ataque"]].append(j)
    ordem = list(range(len(runs)))
    for js in por.values():
        alvo = js[:]
        rng.shuffle(alvo)
        for a, b in zip(js, alvo):
            ordem[a] = b
    return [runs[o]["cont"] for o in ordem], [runs[o]["dominante"] for o in ordem]


# ---------------------------------------------------------------- relatório
def analisar(todos, gemeos=(), perms=200, seed=0):
    runs = [r for r in todos if r.get("analise", True)]
    y = [r["y"] for r in runs]
    parados = [r for r in todos if not r.get("agiu", r["dominante"] != "NOTHING")]
    # ruído: runs que não agiram, centrados por grupo (rep0 / rep≥1), + gêmeos se houver
    res = []
    for g in (True, False):
        v = [r["y"] for r in parados if r["rep0"] is g]
        if len(v) > 1:
            m = statistics.mean(v)
            res += [x - m for x in v]
    res += list(gemeos)
    var_ruido = statistics.pvariance(res) if len(res) > 1 else float("nan")
    # variância de y que sobra depois do contexto (é ela que as ações poderiam explicar)
    x0, _ = matrizes(runs)
    ya = np.array(y)
    resid = ya - x0 @ _ajusta(x0, ya)
    var_y = float(resid.var())
    teto = 1.0 - var_ruido / var_y if var_y > 0 else float("nan")

    r2 = statistics.mean(r2_fora(runs, seed=s) for s in range(5))
    ganho, n_seg, n_nao = ganho_regra(runs, seed=seed)
    rng = random.Random(seed)
    nulo_r2, nulo_g = [], []
    for _ in range(perms):
        cont, dom = embaralhar(runs, rng)
        nulo_r2.append(r2_fora(runs, cont, seed=seed))
        nulo_g.append(ganho_regra(runs, dom, seed=seed)[0])
    p_r2 = (1 + sum(v >= r2 for v in nulo_r2)) / (1 + len(nulo_r2))
    nulo_g = [v for v in nulo_g if v == v]
    p_g = (1 + sum(v >= ganho for v in nulo_g)) / (1 + len(nulo_g)) if ganho == ganho else 1.0
    return dict(n=len(runs), cenarios=len({r["sid"] for r in runs}), parados=len(parados),
                parados_pol=dict(collections.Counter(r["politica"] for r in parados)), n_gemeos=len(gemeos),
                dp_ruido=var_ruido ** 0.5, dp_y=var_y ** 0.5, teto=teto, r2=r2,
                r2_nulo95=sorted(nulo_r2)[int(0.95 * (len(nulo_r2) - 1))] if nulo_r2 else float("nan"),
                p_r2=p_r2, ganho=ganho, n_seg=n_seg, n_nao=n_nao,
                ganho_nulo95=sorted(nulo_g)[int(0.95 * (len(nulo_g) - 1))] if nulo_g else float("nan"),
                p_ganho=p_g)


def veredito(m):
    a = m["r2"] > 0 and m["p_r2"] < ALFA
    b = m["ganho"] > 0 and m["p_ganho"] < ALFA
    return "APRENDÍVEL" if a and b else "FRACO" if a or b else "NÃO"


def tabela_acoes(runs, dp_ruido):
    linhas = [f"{'ataque':<14} {'ação dominante':<18} {'n':>4} {'ΔSLA médio':>10} {'IC95':>17} {'÷ ruído':>8}"]
    grupos = collections.defaultdict(list)
    for r in runs:
        grupos[(r["ataque"], r["dominante"])].append(r["y"])
    for (ataque, dom), ys in sorted(grupos.items(), key=lambda kv: (kv[0][0], -statistics.mean(kv[1]))):
        if len(ys) < 3:
            continue
        m = statistics.mean(ys)
        ep = statistics.stdev(ys) / len(ys) ** 0.5
        linhas.append(f"{ataque:<14} {dom:<18} {len(ys):>4} {m:>+10.3f} [{m - 1.96 * ep:+.3f}, {m + 1.96 * ep:+.3f}] "
                      f"{m / dp_ruido if dp_ruido else float('nan'):>+8.2f}")
    return "\n".join(linhas)


def relatorio(runs, m):
    v = veredito(m)
    return "\n".join([
        f"runs AD analisados: {m['n']} em {m['cenarios']} cenários | gêmeos: {m['n_gemeos']}",
        f"runs sem nenhuma ação (medem o ruído): {m['parados']} {m.get('parados_pol', '')}",
        "",
        "1. TETO PELO RUÍDO",
        f"   dp do ruído (mesma ação, de novo)        {m['dp_ruido']:.3f}",
        f"   dp de y depois do contexto               {m['dp_y']:.3f}",
        f"   fração de y que NÃO é ruído (teto)       {m['teto']:.2f}",
        "2. R² DAS AÇÕES EM CENÁRIOS NOVOS",
        f"   obtido {m['r2']:+.3f} | por sorte (95%) {m['r2_nulo95']:+.3f} | p = {m['p_r2']:.3f}",
        "3. GANHO DA REGRA APRENDIDA EM CENÁRIOS NOVOS",
        f"   seguiu − não seguiu {m['ganho']:+.3f} SLA ({m['n_seg']} × {m['n_nao']} runs) = "
        f"{m['ganho'] / m['dp_ruido'] if m['dp_ruido'] else float('nan'):+.2f}× o ruído",
        f"   por sorte (95%) {m['ganho_nulo95']:+.3f} | p = {m['p_ganho']:.3f}",
        "",
        f"VEREDITO: {v}",
        {"APRENDÍVEL": "as ações explicam o resultado em cenários novos acima do que o ruído daria — há o que aprender",
         "FRACO": "só um dos dois testes passa — há indício de sinal, mas fraco para confiar",
         "NÃO": "as ações não explicam o resultado além do ruído — o modelo aprenderia ruído"}[v],
        "",
        "EFEITO POR AÇÃO (no próprio dado; ÷ ruído = quantos 'ruídos' o efeito vale)",
        tabela_acoes([r for r in runs if r.get("analise", True)], m["dp_ruido"]),
    ])


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("roots", nargs="+", type=Path)
    p.add_argument("--politica", nargs="*", default=None, help="só estas políticas (recomendado: mixture)")
    p.add_argument("--gemeos", type=Path, nargs="*", default=None,
                   help="raízes dos gêmeos de controle (runs_v3_gemeos de cada máquina); NÃO as passe como roots")
    p.add_argument("--perms", type=int, default=200)
    p.add_argument("--reps", type=int, nargs="+", default=None,
                   help="só estas repetições do AD (ex.: 0 = a que tem a mesma semente de tráfego do A0)")
    p.add_argument("--split", type=Path, default=None, help="arquivo do split (configs/split_v3.json)")
    p.add_argument("--chave", default="train", help="com --split: só os cenários desta lista (padrão train)")
    p.add_argument("--so-sorteadas", action="store_true",
                   help="opcional: testa só as ações do modo 'random' da mixture (precisa do modo gravado, v3)")
    args = p.parse_args(argv)
    runs = carregar(args.roots, args.politica, so_sorteadas=args.so_sorteadas,
                    reps=set(args.reps) if args.reps else None)
    if args.split:
        import json as _json
        manter = set(_json.loads(args.split.read_text())[args.chave])
        runs = [r for r in runs if r["sid"] in manter]
        print(f"split: só os cenários de '{args.chave}' ({len({r['sid'] for r in runs})} com dados)")
    analise = [r for r in runs if r["analise"]]
    n_mesma = sum(r["mesma_semente"] for r in analise)
    print(f"AD comparados com o A0 da mesma semente: {n_mesma}/{len(analise)}"
          + ("" if n_mesma == len(analise) else " (os outros usam o A0 da rep 0: a diferença de tráfego entra no y)"))
    if len({r["sid"] for r in analise}) < 10:
        print(f"poucos cenários ({len({r['sid'] for r in analise})}) — precisa de pelo menos 10")
        return
    politicas = collections.Counter(r["politica"] for r in analise)
    print("políticas:", dict(politicas))
    if args.so_sorteadas:
        print("--so-sorteadas: só as ações do modo 'random' são testadas; as das regras entram como controle")
    print("todas as ações testadas" if not args.so_sorteadas else "",
          "(obs.: 70% das ações da mixture vêm de regras que reagem ao estado; o teste não vê o estado, o DT vê)")
    print(f"poder: com {len({r['sid'] for r in analise})} cenários só efeitos grandes aparecem "
          "(~150 cenários para um efeito do tamanho do ruído; ~400 para metade)")
    gemeos = ruido_gemeos(args.roots, args.gemeos) if args.gemeos else []
    m = analisar(runs, gemeos, args.perms)
    print(relatorio(runs, m))


if __name__ == "__main__":
    main()
