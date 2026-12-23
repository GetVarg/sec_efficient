"""Relatório de qualidade do dataset gerado.

Lê os `runs/` (steps.csv + manifest.json), calcula estatísticas de violação de
SLA, detecção e recompensa — por tipo de ataque e por variante — e escreve um
HTML com gráficos (Chart.js), além de um resumo no terminal e um stats.json.

Uso:
  python -m scripts.quality_report runs [runs/<outra> ...] --output relatorio
"""

import argparse
import csv
import json
import statistics
from collections import defaultdict
from pathlib import Path


def iter_steps(roots):
    """Percorre cada passo de cada run concluído, com o seu manifesto."""
    for root in roots:
        for pronto in Path(root).glob("w*/*/pronto"):
            steps = pronto / "steps.csv"
            if not steps.exists():
                continue
            manifest = pronto / "manifest.json"
            meta = json.loads(manifest.read_text()) if manifest.exists() else {}
            with steps.open(encoding="utf8") as stream:
                for row in csv.DictReader(stream):
                    yield row, meta


def group_violation(obs):
    """Retorna (violou?, maior excesso de SLA) entre os grupos do passo."""
    worst = 0.0
    violated = False
    for entity, sla in zip(obs["entity_type"], obs["sla"]):
        if entity != "HOST_GROUP":
            continue
        margin = min(sla[1:])  # margens de latência, jitter e perda
        if margin < 0:
            violated = True
            worst = max(worst, -margin)
    return violated, worst


def detected(obs):
    return any(
        obs["attack_detected"][i]
        for i, entity in enumerate(obs["entity_type"])
        if entity == "HOST_GROUP"
    )


def summarize(roots):
    by_type = defaultdict(lambda: {"passos": 0, "violou": 0, "detectou": 0, "excessos": []})
    by_variant = defaultdict(lambda: {"passos": 0, "violou": 0, "excessos": []})
    action_classes = defaultdict(int)
    rewards = []
    runs = set()

    for row, meta in iter_steps(roots):
        obs = json.loads(row["observation"])
        truth = json.loads(row["ground_truth"])
        runs.add(meta.get("run") or f"{row.get('episode')}-{row.get('variant')}")
        violated, worst = group_violation(obs)
        action_classes[row.get("action_class", "?")] += 1
        try:
            rewards.append(float(row.get("reward")))
        except (TypeError, ValueError):
            pass

        attack_type = truth.get("attack_type")  # None nos passos sem ataque
        if attack_type:
            bucket = by_type[attack_type]
            bucket["passos"] += 1
            bucket["violou"] += int(violated)
            bucket["detectou"] += int(detected(obs))
            if violated:
                bucket["excessos"].append(worst)

        variant = by_variant[row.get("variant", "?")]
        variant["passos"] += 1
        variant["violou"] += int(violated)
        if violated:
            variant["excessos"].append(worst)

    def finish(bucket, extra=()):
        passos = bucket["passos"] or 1
        out = {
            "passos": bucket["passos"],
            "taxa_violacao": round(bucket["violou"] / passos, 3),
            "excesso_medio": round(statistics.mean(bucket["excessos"]), 4) if bucket["excessos"] else 0.0,
            "excesso_max": round(max(bucket["excessos"]), 4) if bucket["excessos"] else 0.0,
        }
        for key in extra:
            out[key] = round(bucket[key] / passos, 3)
        return out

    return {
        "runs": len(runs),
        "por_tipo": {k: finish(v, ("detectou",)) for k, v in sorted(by_type.items())},
        "por_variante": {k: finish(v) for k, v in sorted(by_variant.items())},
        "classes_de_acao": dict(action_classes),
        "recompensa": {
            "n": len(rewards),
            "media": round(statistics.mean(rewards), 4) if rewards else 0.0,
            "min": round(min(rewards), 4) if rewards else 0.0,
            "max": round(max(rewards), 4) if rewards else 0.0,
        },
    }


HTML = """<!DOCTYPE html><html lang="pt-br"><head><meta charset="utf8">
<title>Qualidade do dataset</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4"></script>
<style>body{font-family:system-ui,sans-serif;margin:24px;max-width:1000px}
h1{font-weight:500}.grid{display:grid;grid-template-columns:1fr 1fr;gap:24px}
canvas{max-height:300px}</style></head><body>
<h1>Qualidade do dataset</h1>
<p id="resumo"></p>
<div class="grid">
<div><h3>Taxa de violação por tipo de ataque</h3><canvas id="viol"></canvas></div>
<div><h3>Taxa de detecção por tipo de ataque</h3><canvas id="det"></canvas></div>
<div><h3>Excesso médio de SLA por tipo</h3><canvas id="exc"></canvas></div>
<div><h3>Taxa de violação por variante</h3><canvas id="var"></canvas></div>
</div>
<script>const D=__DATA__;
document.getElementById('resumo').textContent=
 `${D.runs} trajetórias · recompensa média ${D.recompensa.media} (min ${D.recompensa.min}, max ${D.recompensa.max})`;
const tipos=Object.keys(D.por_tipo);
const bar=(id,labels,vals,lbl)=>new Chart(document.getElementById(id),
 {type:'bar',data:{labels,datasets:[{label:lbl,data:vals}]},
  options:{scales:{y:{beginAtZero:true}},plugins:{legend:{display:false}}}});
bar('viol',tipos,tipos.map(t=>D.por_tipo[t].taxa_violacao),'violação');
bar('det',tipos,tipos.map(t=>D.por_tipo[t].detectou),'detecção');
bar('exc',tipos,tipos.map(t=>D.por_tipo[t].excesso_medio),'excesso');
const vs=Object.keys(D.por_variante);
bar('var',vs,vs.map(v=>D.por_variante[v].taxa_violacao),'violação');
</script></body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, default=Path("relatorio"))
    args = parser.parse_args()

    stats = summarize(args.roots)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf8")
    (args.output / "index.html").write_text(HTML.replace("__DATA__", json.dumps(stats)), encoding="utf8")

    print(f"{stats['runs']} trajetórias | recompensa média {stats['recompensa']['media']}")
    print("por tipo de ataque:")
    for tipo, d in stats["por_tipo"].items():
        print(f"  {tipo:7} passos={d['passos']:4} violou={d['taxa_violacao']:.2f} "
              f"detectou={d['detectou']:.2f} excesso_méd={d['excesso_medio']:.4f}")
    print("por variante:")
    for v, d in stats["por_variante"].items():
        print(f"  {v}  passos={d['passos']:4} violou={d['taxa_violacao']:.2f} excesso_méd={d['excesso_medio']:.4f}")
    print(f"relatório em {args.output}/index.html")


if __name__ == "__main__":
    main()
