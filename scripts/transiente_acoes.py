"""Por que as ações pioram o SLA na coleta v4? Dois testes com os dados já coletados (PLANO §18.7).

Nos MESMOS cenários, a mixture da v3 dava Δ ≈ 0 ou positivo; a da v4 dá negativo até em réplica e rollback.
Três mudanças da v4 poderiam explicar:
  (a) filtrar_origem bloqueia clientes legítimos marcados pelo Snort (falso positivo);
  (b) port_hopping (e o rollback dele) agora derruba o serviço por 4 s;
  (c) a ação entra logo ANTES da janela (action_timing: window): toda ação é medida na transição.

TESTE 1 — sem as ações suspeitas: Δ = ΣSLA(AD) − ΣSLA(A0) dos runs AD por grupo de ações usadas. Se os runs
  sem filtrar_origem e sem port_hopping ficarem ≈ 0 (como a v3), o custo vem de (a)/(b); se ficarem negativos,
  sobra (c).
TESTE 2 — perfil da transição, janela a janela, só na rep 0 (mesma semente do A0): para cada ação aplicada
  no passo t, SLA_AD − SLA_A0 na janela t (a que mede a ação logo que entra) e nas janelas t+1 e t+2. Se a
  janela t for bem pior que t+1 e t+2, a transição está sendo medida (c).

  python -m scripts.transiente_acoes runs_v4 ~/espelho_v4/*/runs_v4
"""
import argparse
import collections
import json
import random
import re
import statistics
from pathlib import Path

RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r(?P<rep>\d+)$")
SUSPEITAS = {"filtrar_origem", "port_hopping"}


def _carregar(cen, pasta):
    from coord_seg_sla.learning.reward import RewardConfig, episode_rewards, load_run
    _, rows = load_run(pasta)
    sla = episode_rewards(cen, rows, RewardConfig(lam_op=0.15, rollback_bonus=0.05))["sla"]
    acoes = [r["action"]["action_type"].split(":")[0] for r in rows[1:]]
    return sla, acoes


def _ic(v, n=2000):
    rng = random.Random(0)
    m = sorted(statistics.mean(rng.choices(v, k=len(v))) for _ in range(n))
    return m[int(0.025 * n)], m[int(0.975 * n)]


def _fmt(v):
    if len(v) < 5:
        return f"— (n={len(v)})"
    lo, hi = _ic(v)
    return f"{statistics.mean(v):+.3f} [{lo:+.3f}; {hi:+.3f}] n={len(v)}"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("raizes", nargs="+")
    args = p.parse_args(argv)
    runs = {}
    for raiz in args.raizes:
        for pronto in Path(raiz).glob("w*/*/pronto"):
            m = RUN.match(pronto.parent.name)
            if m and (pronto / "steps.csv").exists():
                runs.setdefault(m["sid"], {})[(m["variant"], int(m["rep"]))] = pronto

    grupos = collections.defaultdict(list)          # teste 1: Δ do episódio por grupo
    perfil = collections.defaultdict(lambda: collections.defaultdict(list))   # teste 2: ação -> desloc -> Δ
    for sid, rs in runs.items():
        if ("A0", 0) not in rs:
            continue
        try:
            cen = json.loads((rs[("A0", 0)] / "manifest.json").read_text())["scenario"]
            a0, _ = _carregar(cen, rs[("A0", 0)])
        except (OSError, ValueError, KeyError):
            continue
        for (var, rep), pasta in rs.items():
            if var != "AD":
                continue
            try:
                sla, acoes = _carregar(cen, pasta)
            except (OSError, ValueError, KeyError):
                continue
            usadas = set(acoes) - {"NOTHING"}
            delta = sum(sla) - sum(a0)
            if not usadas:
                grupos["nenhuma ação"].append(delta)
            elif not usadas & SUSPEITAS:
                grupos["sem filtrar_origem e sem port_hopping"].append(delta)
                if "rollback" not in usadas:
                    grupos["  ... e sem rollback"].append(delta)
            if "filtrar_origem" in usadas:
                grupos["com filtrar_origem"].append(delta)
            if "port_hopping" in usadas:
                grupos["com port_hopping"].append(delta)
            if rep != 0 or len(sla) != len(a0):
                continue
            for t, acao in enumerate(acoes):
                if acao == "NOTHING":
                    continue
                for d in (0, 1, 2):
                    if t + d < len(sla):
                        perfil[acao][d].append(sla[t + d] - a0[t + d])

    print("TESTE 1 — Δ do episódio (ΣSLA AD − ΣSLA A0) por grupo de ações usadas no run")
    for g in ("nenhuma ação", "sem filtrar_origem e sem port_hopping", "  ... e sem rollback",
              "com filtrar_origem", "com port_hopping"):
        print(f"  {g:<40} {_fmt(grupos[g])}")
    print("\nTESTE 2 — perfil da transição (rep 0): SLA_AD − SLA_A0 na janela em que a ação entra (t) e depois")
    print(f"  {'ação':<18} {'janela t':>32} {'t+1':>32} {'t+2':>32}")
    for acao in sorted(perfil, key=lambda a: -len(perfil[a][0])):
        print(f"  {acao:<18} " + " ".join(f"{_fmt(perfil[acao][d]):>32}" for d in (0, 1, 2)))
    print("\nLeitura: TESTE 1 — 'sem filtrar e sem port_hopping' ≈ 0 → o custo vem do filtro e do reinício;"
          " negativo → sobra o momento da ação. TESTE 2 — janela t bem pior que t+1/t+2 → a transição é medida.")


if __name__ == "__main__":
    main()
