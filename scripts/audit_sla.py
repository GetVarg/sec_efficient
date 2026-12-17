"""Auditoria offline de SLA por serviço, critério, variante e fase.

Uso: python -m scripts.audit_sla runs --output auditoria_sla [--plots]
Os tempos são nominais (janelas de medição), não tempos de relógio.
"""
import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path

from coord_seg_sla.core.sla import excess
from coord_seg_sla.core.percentiles import sla_value

CRITERIA = {
    "latencia": (2, "tolerable_latency_s"),
    "jitter": (6, "tolerable_jitter_s"),
    "perda": (27, "tolerable_loss"),
}
PHASES = ("antes", "durante", "depois")
VARIANTS = ("00", "A0", "AD")
AXES = (*CRITERIA, "qualquer")


def metrics_for_step(obs, classes, percentile=None):
    """Ordem dos grupos: a mesma usada por core.observation.observe()."""
    groups = sorted(classes)
    indices = [i for i, kind in enumerate(obs["entity_type"]) if kind == "HOST_GROUP"]
    if len(groups) != len(indices) or not groups:
        raise ValueError("Grupos do manifesto incompatíveis com a observação")
    for group, i in zip(groups, indices):
        for criterion, (column, key) in CRITERIA.items():
            if percentile is not None and criterion != "perda":
                metric = "latency_s" if criterion == "latencia" else "jitter_s"
                value = sla_value(obs["sla_percentiles"][group], metric, percentile)
            else:
                value = float(obs["kpi"][i][column])
            threshold = float(classes[group][key])
            if value < 0:
                raise ValueError(f"KPI negativo: {group}/{criterion}")
            d = excess(value, threshold)
            yield dict(grupo=group, classe=classes[group]["sla_class"], criterio=criterion,
                       valor=value, limite=threshold, excesso_relativo=d,
                       severidade=d / (1 + d), violou=int(d > 0))


def recovery_after(rows, criterion, window_s):
    """Primeiro intervalo conforme de W segundos após o fim da fase durante."""
    if not math.isfinite(window_s) or window_s <= 0:
        raise ValueError("Janela de recuperação deve ser positiva")
    during = [r for r in rows if r["fase"] == "durante"]
    after = [r for r in rows if r["fase"] == "depois"]
    if not during or not after:
        return dict(status="fase_ausente", ttr_s=None, reincidencia=None)
    if not any(r[criterion] > 0 for r in during + after):
        return dict(status="sem_violacao", ttr_s=None, reincidencia=None)
    elapsed = clear = 0.0
    start = 0.0
    seen_violation = any(r[criterion] > 0 for r in during)
    for i, row in enumerate(after):
        dt = row["duracao_s"]
        if row[criterion] > 0:
            seen_violation = True
            clear = 0.0
        elif seen_violation:
            if clear == 0:
                start = elapsed
            clear += dt
            if clear + 1e-9 >= window_s:
                return dict(status="recuperada", ttr_s=start,
                            reincidencia=any(r[criterion] > 0 for r in after[i+1:]))
        elapsed += dt
    return dict(status="nao_confirmada", ttr_s=None, reincidencia=None)


def _write_csv(path, rows, fields):
    with path.open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def export_sla(runs, output, recovery_s=5.0, plots=False, percentile=None):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if not math.isfinite(recovery_s) or recovery_s <= 0:
        raise ValueError("Janela de recuperação deve ser positiva")
    summary = defaultdict(lambda: dict(janelas=0, janelas_violadas=0,
                                      observado_s=0.0, violacao_s=0.0,
                                      integral_severidade_s=0.0, pico_severidade=0.0))
    pairs = defaultdict(dict)
    recoveries = []
    warnings = []
    modes = set()
    common = ["cenario", "seed", "repeticao", "maquina", "variante", "passo", "fase",
              "tempo_inicio_s", "tempo_fim_s", "duracao_s"]
    group_fields = common + ["grupo", "classe", "criterio", "valor", "limite",
                             "excesso_relativo", "severidade", "violou"]
    run_fields = common + list(AXES)
    with (
        (output / "sla_grupos.csv").open("w", encoding="utf8", newline="") as gf,
        (output / "sla_timeline.csv").open("w", encoding="utf8", newline="") as rf,
    ):
        gw = csv.DictWriter(gf, fieldnames=group_fields)
        rw = csv.DictWriter(rf, fieldnames=run_fields)
        gw.writeheader()
        rw.writeheader()
        for pronto, meta, raw_rows in runs:
            scenario = meta["scenario"]
            operational = scenario.get("sla_percentile")
            if percentile is not None and operational != 95:
                raise ValueError("Auditoria por percentis exige limiares calibrados no P95")
            selected = percentile if percentile is not None else operational
            modes.add(selected)
            if len(modes) > 1:
                raise ValueError("Não misture conjuntos antigos e novos na mesma auditoria")
            variant = meta["variant"]
            if variant not in VARIANTS:
                raise ValueError(f"Variante inválida: {variant} ({pronto})")
            key = (scenario["id"], meta["repetition"], meta["machine"])
            if variant in pairs[key]:
                raise ValueError(f"Variante duplicada: {key}/{variant}")
            if not raw_rows:
                raise ValueError(f"Episódio vazio: {pronto}")
            elapsed = 0.0
            timeline = []
            for i, row in enumerate(raw_rows):
                phase = json.loads(row["resources"])["phase"]
                dt = float(row["duration_s"])
                if (phase not in PHASES or not math.isfinite(dt) or dt <= 0
                        or int(row["step"]) != i or row["variant"] != variant):
                    raise ValueError(f"Passo inválido: {pronto}/{i}")
                identity = dict(cenario=key[0], seed=scenario["seed"], repeticao=key[1],
                                maquina=key[2], variante=variant, passo=i, fase=phase,
                                tempo_inicio_s=elapsed, tempo_fim_s=elapsed + dt,
                                duracao_s=dt)
                maxima = dict.fromkeys(CRITERIA, 0.0)
                for entry in metrics_for_step(json.loads(row["observation"]), scenario["classes"], selected):
                    gw.writerow(dict(identity, **entry))
                    criterion = entry["criterio"]
                    maxima[criterion] = max(maxima[criterion], entry["severidade"])
                maxima["qualquer"] = max(maxima.values())
                point = dict(identity, **maxima)
                rw.writerow(point)
                timeline.append(point)
                elapsed += dt
                for criterion, v in maxima.items():
                    bucket = summary[(variant, phase, criterion)]
                    bucket["janelas"] += 1
                    bucket["janelas_violadas"] += int(v > 0)
                    bucket["observado_s"] += dt
                    bucket["violacao_s"] += dt * int(v > 0)
                    bucket["integral_severidade_s"] += dt * v
                    bucket["pico_severidade"] = max(bucket["pico_severidade"], v)
            grid = [(r["fase"], r["duracao_s"]) for r in timeline]
            phase_totals = [sum(dt for f, dt in grid if f == p) for p in PHASES]
            planned = scenario["phases"]
            if (len(planned) != 3 or any(not math.isclose(a, b, abs_tol=1e-8)
                    for a, b in zip(phase_totals, planned))
                    or [PHASES.index(f) for f, _ in grid] != sorted(PHASES.index(f) for f, _ in grid)):
                warnings.append(f"Fases observadas diferem do manifesto: {key}/{variant}")
            pairs[key][variant] = dict(grid=grid, timeline=timeline, classes=scenario["classes"])
            if variant != "00":
                for criterion in AXES:
                    recoveries.append(dict(cenario=key[0], repeticao=key[1], maquina=key[2],
                                           variante=variant, criterio=criterion,
                                           **recovery_after(timeline, criterion, recovery_s)))
    if not pairs:
        raise ValueError("Nenhum episódio concluído encontrado")
    for key, variants in pairs.items():
        if set(variants) != set(VARIANTS):
            warnings.append(f"Pareamento incompleto: {key}, presentes={sorted(variants)}")
        reference = next(iter(variants.values()))
        if any(v["grid"] != reference["grid"] or v["classes"] != reference["classes"]
               for v in variants.values()):
            warnings.append(f"Janelas ou limites diferentes no par: {key}")
            continue
        if plots:
            plot_pair(key, variants, output)
    summaries = []
    for (variant, phase, criterion), bucket in sorted(summary.items(), key=lambda item: (
            VARIANTS.index(item[0][0]), PHASES.index(item[0][1]), AXES.index(item[0][2]))):
        summaries.append(dict(variante=variant, fase=phase, criterio=criterion, **bucket,
                              taxa_violacao=bucket["violacao_s"] / bucket["observado_s"],
                              severidade_media=bucket["integral_severidade_s"] / bucket["observado_s"]))
    _write_csv(output / "sla_fases.csv", summaries, list(summaries[0]))
    _write_csv(output / "sla_recuperacao.csv", recoveries,
               ["cenario", "repeticao", "maquina", "variante", "criterio", "status", "ttr_s", "reincidencia"])
    result = dict(grupos_pareamento=len(pairs), episodios=sum(map(len, pairs.values())),
                  janela_recuperacao_s=recovery_s, percentil=next(iter(modes)), avisos=warnings)
    (output / "sla_validacao.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf8")
    print(f"SLA: {result['episodios']} episódios em {len(pairs)} grupos de pareamento")
    print("Var Fase      Critério     Janelas   Violação(s)   Taxa       Severidade média")
    for row in summaries:
        print(f"{row['variante']:3} {row['fase']:9} {row['criterio']:12} "
              f"{row['janelas']:7} {row['violacao_s']:13.1f} {row['taxa_violacao']:8.1%} "
              f"{row['severidade_media']:16.4f}")
    for warning in warnings:
        print("AVISO:", warning)
    print(f"Arquivos em {output}")
    return result


def plot_pair(key, variants, output):
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(3, 1, figsize=(9, 7), sharex=True)
    reference = next(iter(variants.values()))["timeline"]
    for ax, criterion in zip(axes, CRITERIA):
        for row in reference:
            if row["fase"] == "durante":
                ax.axvspan(row["tempo_inicio_s"], row["tempo_fim_s"], color="0.85", alpha=0.5, linewidth=0)
        for variant in VARIANTS:
            if variant not in variants:
                continue
            timeline = variants[variant]["timeline"]
            x = [r["tempo_inicio_s"] for r in timeline] + [timeline[-1]["tempo_fim_s"]]
            y = [r[criterion] for r in timeline] + [timeline[-1][criterion]]
            ax.step(x, y, where="post", label=variant, linewidth=1.8)
        ax.set_ylabel(criterion.capitalize())
        ax.set_ylim(-0.025, 1.025)
        ax.grid(axis="y", alpha=0.25)
    axes[0].legend(loc="upper right")
    axes[-1].set_xlabel("Tempo nominal (s)")
    fig.suptitle(f"SLA por critério | seed {reference[0]['seed']} | repetição {key[1]}\n"
                 "Maior severidade entre serviços; cinza = fase durante", fontsize=11)
    fig.tight_layout()
    # Normaliza o nome da máquina para uso no caminho.
    path = output / "graficos"
    path.mkdir(exist_ok=True)
    machine = "".join(c if c.isalnum() or c in "-_" else "_" for c in key[2])
    fig.savefig(path / f"{key[0]}-r{key[1]}-{machine}.png", dpi=160)
    plt.close(fig)


def main():
    from scripts.audit import iter_runs
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, default=Path("auditoria_sla"))
    parser.add_argument("--recovery-s", type=float, default=5.0)
    parser.add_argument("--plots", action="store_true", help="gera PNGs (requer matplotlib)")
    parser.add_argument("--percentile", type=int, choices=(95, 99))
    args = parser.parse_args()
    if args.plots:
        try:
            import matplotlib
        except ImportError:
            parser.error("--plots requer matplotlib; remova a opção para gerar apenas CSVs")
        matplotlib.use("Agg")
    export_sla(iter_runs(args.roots), args.output, args.recovery_s, args.plots, args.percentile)


if __name__ == "__main__":
    main()
