"""Tempo dos runs: episódio × montagem (scripts/tempo_runs.py)."""
import json
import os

from scripts.tempo_runs import tempos


def _run(raiz, nome, t_fim, dur, hosts=50):
    p = raiz / "w0" / nome / "pronto"
    p.mkdir(parents=True)
    (p / "manifest.json").write_text(json.dumps(dict(scenario=dict(topology={f"h{i}": {} for i in range(hosts)}))))
    (p / "steps.csv").write_text("step,duration_s,processing_s\n" + "".join(f"{i},{dur},1.0\n" for i in range(6)))
    os.utime(p, (t_fim, t_fim))


def test_separa_episodio_de_montagem(tmp_path):
    _run(tmp_path, "s1-00-nothing-r0", 1000, 2.5)
    _run(tmp_path, "s1-A0-nothing-r0", 1000 + 180, 2.5)     # 3 min no total, 21 s de episódio
    t = tempos([tmp_path])
    assert len(t) == 1 and t[0]["total"] == 180 and t[0]["episodio"] == 21.0 and t[0]["hosts"] == 50
