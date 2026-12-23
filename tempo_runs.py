"""Tempo e processamento por run (v1 ou v2): `python tempo_runs.py <raiz> [N]` (amostra de N runs, padrão 150)."""
import csv, json, statistics as st, sys
from pathlib import Path

csv.field_size_limit(10 ** 9)
root, limit = Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 150
rows = []
for manifest in sorted(root.glob("**/pronto/manifest.json"))[:limit]:
    meta = json.loads(manifest.read_text(encoding="utf8"))
    with (manifest.parent / "steps.csv").open(newline="", encoding="utf8") as stream:
        steps = list(csv.DictReader(stream))
    over = [json.loads(r["resources"]).get("processing_over_budget") for r in steps]
    rows.append((meta["variant"], len(steps), sum(float(r["duration_s"]) for r in steps),
                 sum(float(r["processing_s"]) for r in steps), len(meta["scenario"]["topology"]),
                 sum(bool(o) for o in over) / len(over), st.mean(float(r["processing_s"]) for r in steps)))
print(f"{root}: {len(rows)} runs amostrados")
for variant in ("00", "A0", "AD"):
    sel = [r for r in rows if r[0] == variant]
    if sel:
        print(f"  {variant} n={len(sel):3d} passos={st.mean(r[1] for r in sel):4.1f} janela_total={st.mean(r[2] for r in sel):5.1f}s "
              f"proc_total={st.mean(r[3] for r in sel):6.1f}s proc/passo={st.mean(r[6] for r in sel):5.2f}s "
              f"acima_orc={st.mean(r[5] for r in sel):.2f} hosts={st.mean(r[4] for r in sel):4.0f}")
