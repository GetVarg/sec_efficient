"""Recálculo do SLA com outras regras (scripts/recalcular_sla.py), sem Mininet."""
import csv
import json
import sys

import pytest

from scripts.recalcular_sla import REGRAS, aplicar, carregar, checar_atual, main, recalibrar, valores

NOMES = ["a", "b"]
TOL = dict(tolerable_latency_s=0.1, tolerable_jitter_s=0.02, tolerable_loss=0.05, sla_class="padrao")
BASE = {g: dict(latency_s=0.05, jitter_s=0.01, loss=0.0) for g in NOMES}


def _cenario(sid):
    return dict(id=sid, classes={g: dict(TOL) for g in NOMES}, baselines=BASE,
                topology={f"h{i}": dict(default_path_switch=NOMES[i % 2]) for i in range(4)}, reserve=2)


def _stats(n, p50, p95):
    vazio = dict(n=0, mean=None, p50=None, p95=None, p99=None)
    lat = dict(n=n, mean=p50, p50=p50, p95=p95, p99=p95) if n else vazio
    jit = dict(n=max(0, n - 1), mean=0.005, p50=0.005, p95=0.01, p99=0.01) if n > 1 else vazio
    return {"latency_s": lat, "jitter_s": jit}


def _run(raiz, sid, variante, nome, janelas, rep=0, acao="NOTHING"):
    """janelas: lista de (n, p50, p95, perda) para o grupo 'a' (o 'b' fica sempre bem)."""
    pasta = raiz / f"{sid}-{variante}-{nome}-r{rep}" / "pronto"
    pasta.mkdir(parents=True)
    (pasta / "manifest.json").write_text(json.dumps(dict(variant=variante, scenario=_cenario(sid))))
    with (pasta / "steps.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["step", "action", "observation", "resources"])
        w.writeheader()
        for t, (n, p50, p95, perda) in enumerate(janelas):
            pct = {"a": _stats(n, p50, p95), "b": _stats(10, 0.04, 0.05)}
            kpi = [[0.0] * 29 for _ in range(4)]
            kpi[0][27] = perda
            sla = []
            for i, g in enumerate(NOMES):
                lat = pct[g]["latency_s"]["p95"]
                jit = pct[g]["jitter_s"]["p95"]
                sla.append([1, TOL["tolerable_latency_s"] - (2.0 if lat is None else lat),
                            TOL["tolerable_jitter_s"] - (0.0 if jit is None else jit),
                            TOL["tolerable_loss"] - kpi[i][27]])
            sla += [[0, 0, 0, 0], [0, 0, 0, 0]]
            obs = dict(kpi=kpi, sla=sla, attack_detected=[0] * 4, entity_type=["HOST_GROUP"] * 2 + ["LINK"] * 2,
                       mask=[1] * 4, global_features=[], sla_percentiles=pct)
            res = dict(replicas={g: 1 for g in NOMES}, paths={g: g for g in NOMES}, bandwidth_mbps={g: 10 for g in NOMES})
            w.writerow(dict(step=t, action=json.dumps(dict(action_type=acao if t else "NOTHING", entity_index=0)),
                            observation=json.dumps(obs), resources=json.dumps(res)))
    return pasta


LIMPO = [(6, 0.05, 0.05, 0.0)] * 4
ATAQUE = [(6, 0.05, 0.05, 0.0), (6, 0.08, 0.30, 0.2), (0, None, None, 1.0), (6, 0.06, 0.20, 0.1)]


def _dados(raiz):
    _run(raiz, "s1", "00", "nothing", LIMPO)
    _run(raiz, "s1", "A0", "nothing", ATAQUE)
    _run(raiz, "s1", "AD", "dt", [(6, 0.05, 0.05, 0.0), (6, 0.07, 0.25, 0.2), (1, 0.4, 0.4, 0.8), (6, 0.06, 0.2, 0.1)])
    _run(raiz, "s1", "AD", "dt", ATAQUE[:1] + [(6, 0.06, 0.1, 0.1)] * 3, rep=1, acao="port_hopping:x")


def test_regra_atual_reproduz_o_gravado(tmp_path):
    _dados(tmp_path / "w0")
    cen = carregar([tmp_path])
    from coord_seg_sla.learning.reward import load_run
    cache = {p: load_run(p) for c in cen.values() for p in [c["00"], c["A0"]] + [x[2] for x in c["AD"]]}
    assert checar_atual(cen, cache) < 1e-9


def test_janela_vazia_so_pela_perda():
    from coord_seg_sla.learning.reward import load_run  # noqa: F401
    rows = [{"observation": {"sla_percentiles": {"a": _stats(0, None, None)}}}]
    assert valores(rows, "a", "latency_s", REGRAS["atual"]) == [2.0]
    assert valores(rows, "a", "latency_s", REGRAS["p50_perda"]) == [None]


def test_suavizacao_pondera_por_n():
    rows = [{"observation": {"sla_percentiles": {"a": _stats(n, v, v)}}} for n, v in ((2, 0.1), (6, 0.2))]
    assert valores(rows, "a", "latency_s", REGRAS["p50_perda_k2"])[1] == pytest.approx((2 * 0.1 + 6 * 0.2) / 8)


def test_recalibrar_mantem_o_fator_da_classe():
    rows00 = [{"observation": {"sla_percentiles": {"a": _stats(6, 0.03, 0.06), "b": _stats(6, 0.03, 0.06)}}}] * 3
    novas = recalibrar(_cenario("s"), rows00, REGRAS["p50"])
    assert novas["a"]["tolerable_latency_s"] == pytest.approx(0.03 * 0.1 / 0.05)   # base nova × fator 2


def test_main_imprime_tabela(tmp_path, capsys):
    _dados(tmp_path / "w0")
    sys.argv = ["recalcular_sla.py", str(tmp_path)]
    main()
    out = capsys.readouterr().out
    assert "reproduz o gravado: SIM" in out and "p50_perda_k3" in out
