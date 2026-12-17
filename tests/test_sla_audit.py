import csv
import json
from pathlib import Path

import pytest

from scripts.audit_sla import export_sla, metrics_for_step, recovery_after


def test_axes_are_independent():
    kpi = [0.0] * 29
    kpi[2], kpi[6], kpi[27] = 0.020, 0.001, 0.03
    classes = {"g": dict(sla_class="padrao", tolerable_latency_s=0.010,
                         tolerable_jitter_s=0.002, tolerable_loss=0.01)}
    obs = dict(entity_type=["HOST_GROUP", "LINK"], kpi=[kpi, [999.0] * 29])
    result = {r["criterio"]: r for r in metrics_for_step(obs, classes)}
    assert result["latencia"]["severidade"] == pytest.approx(0.5)
    assert result["jitter"]["severidade"] == 0
    assert result["perda"]["severidade"] == pytest.approx(2/3)


def series(values):
    return [dict(fase=f, qualquer=v, duracao_s=2.5) for f, v in values]


def test_recovery_waits_for_sustained_compliance():
    rows = series([("durante", 0.5), ("depois", 0.5), ("depois", 0), ("depois", 0)])
    assert recovery_after(rows, "qualquer", 5) == dict(status="recuperada", ttr_s=2.5,
                                                       reincidencia=False)
    assert recovery_after(rows[:-1], "qualquer", 5)["status"] == "nao_confirmada"


def test_recovery_no_violation_and_relapse():
    clean = series([("durante", 0), ("depois", 0), ("depois", 0)])
    assert recovery_after(clean, "qualquer", 5)["status"] == "sem_violacao"
    late = clean + series([("depois", 0.5), ("depois", 0), ("depois", 0)])
    assert recovery_after(late, "qualquer", 5)["ttr_s"] == 7.5
    relapse = series([("durante", 0.5), ("depois", 0), ("depois", 0), ("depois", 0.5)])
    assert recovery_after(relapse, "qualquer", 5)["reincidencia"] is True


def fake_run(variant, phases=(2.5, 5, 7.5)):
    classes = {"g": dict(sla_class="padrao", tolerable_latency_s=0.01,
                         tolerable_jitter_s=0.002, tolerable_loss=0.01)}
    meta = dict(scenario=dict(id="s", seed=1, phases=phases, classes=classes),
                variant=variant, repetition=0, machine="local")
    rows = []
    for phase, n in zip(("antes", "durante", "depois"), phases):
        for _ in range(int(n / 2.5)):
            kpi = [0.0] * 29
            kpi[2] = 0.02 if variant != "00" and phase == "durante" else 0.005
            rows.append(dict(step=str(len(rows)), variant=variant, duration_s="2.5",
                             resources=json.dumps(dict(phase=phase)),
                             observation=json.dumps(dict(entity_type=["HOST_GROUP"], kpi=[kpi]))))
    return Path(variant), meta, rows


def test_export_trio_and_phase_metrics(tmp_path):
    result = export_sla((fake_run(v) for v in ("00", "A0", "AD")), tmp_path)
    assert result["episodios"] == 3
    assert result["avisos"] == []
    with (tmp_path / "sla_fases.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 36
    target = next(r for r in rows if (r["variante"], r["fase"], r["criterio"]) == ("AD", "durante", "latencia"))
    assert float(target["violacao_s"]) == 5
    assert float(target["taxa_violacao"]) == 1
    assert float(target["integral_severidade_s"]) == 2.5
    with (tmp_path / "sla_recuperacao.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert {r["variante"] for r in rows} == {"A0", "AD"}
    assert next(r for r in rows if r["criterio"] == "latencia")["ttr_s"] == "0.0"


def test_incomplete_pair_is_reported(tmp_path):
    result = export_sla([fake_run("00")], tmp_path)
    assert any("Pareamento incompleto" in w for w in result["avisos"])
import csv
import json
from pathlib import Path

import pytest

from scripts.audit_sla import export_sla, metrics_for_step, recovery_after


def test_axes_are_independent():
    kpi = [0.0] * 29
    kpi[2], kpi[6], kpi[27] = 0.020, 0.001, 0.03
    classes = {"g": dict(sla_class="padrao", tolerable_latency_s=0.010,
                         tolerable_jitter_s=0.002, tolerable_loss=0.01)}
    obs = dict(entity_type=["HOST_GROUP", "LINK"], kpi=[kpi, [999.0] * 29])
    result = {r["criterio"]: r for r in metrics_for_step(obs, classes)}
    assert result["latencia"]["severidade"] == pytest.approx(0.5)
    assert result["jitter"]["severidade"] == 0
    assert result["perda"]["severidade"] == pytest.approx(2/3)


def series(values):
    return [dict(fase=f, qualquer=v, duracao_s=2.5) for f, v in values]


def test_recovery_waits_for_sustained_compliance():
    rows = series([("durante", 0.5), ("depois", 0.5), ("depois", 0), ("depois", 0)])
    assert recovery_after(rows, "qualquer", 5) == dict(status="recuperada", ttr_s=2.5,
                                                       reincidencia=False)
    assert recovery_after(rows[:-1], "qualquer", 5)["status"] == "nao_confirmada"


def test_recovery_no_violation_and_relapse():
    clean = series([("durante", 0), ("depois", 0), ("depois", 0)])
    assert recovery_after(clean, "qualquer", 5)["status"] == "sem_violacao"
    late = clean + series([("depois", 0.5), ("depois", 0), ("depois", 0)])
    assert recovery_after(late, "qualquer", 5)["ttr_s"] == 7.5
    relapse = series([("durante", 0.5), ("depois", 0), ("depois", 0), ("depois", 0.5)])
    assert recovery_after(relapse, "qualquer", 5)["reincidencia"] is True


def fake_run(variant, phases=(2.5, 5, 7.5)):
    classes = {"g": dict(sla_class="padrao", tolerable_latency_s=0.01,
                         tolerable_jitter_s=0.002, tolerable_loss=0.01)}
    meta = dict(scenario=dict(id="s", seed=1, phases=phases, classes=classes),
                variant=variant, repetition=0, machine="local")
    rows = []
    for phase, n in zip(("antes", "durante", "depois"), phases):
        for _ in range(int(n / 2.5)):
            kpi = [0.0] * 29
            kpi[2] = 0.02 if variant != "00" and phase == "durante" else 0.005
            rows.append(dict(step=str(len(rows)), variant=variant, duration_s="2.5",
                             resources=json.dumps(dict(phase=phase)),
                             observation=json.dumps(dict(entity_type=["HOST_GROUP"], kpi=[kpi]))))
    return Path(variant), meta, rows


def test_export_trio_and_phase_metrics(tmp_path):
    result = export_sla((fake_run(v) for v in ("00", "A0", "AD")), tmp_path)
    assert result["episodios"] == 3
    assert result["avisos"] == []
    with (tmp_path / "sla_fases.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 36
    target = next(r for r in rows if (r["variante"], r["fase"], r["criterio"]) == ("AD", "durante", "latencia"))
    assert float(target["violacao_s"]) == 5
    assert float(target["taxa_violacao"]) == 1
    assert float(target["integral_severidade_s"]) == 2.5
    with (tmp_path / "sla_recuperacao.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert {r["variante"] for r in rows} == {"A0", "AD"}
    assert next(r for r in rows if r["criterio"] == "latencia")["ttr_s"] == "0.0"


def test_incomplete_pair_is_reported(tmp_path):
    result = export_sla([fake_run("00")], tmp_path)
    assert any("Pareamento incompleto" in w for w in result["avisos"])
