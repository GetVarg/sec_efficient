"""Percentis de transações bem-sucedidas por grupo e janela."""
from math import ceil, isfinite
from statistics import mean

PERCENTILES = (50, 95, 99)


def summarize(values):
    values = sorted(values)
    if any(not isfinite(v) or v < 0 for v in values):
        raise ValueError("Amostra de SLA inválida")
    n = len(values)
    result = {"n": n, "mean": mean(values) if n else None}
    for p in PERCENTILES:
        result[f"p{p}"] = values[ceil(p * n / 100) - 1] if n else None
    return result


def group_percentiles(hosts, samples):
    latency, jitter = [], []
    for host in hosts:
        transactions = samples[host]["probe"]["transactions"]
        delays = [float(t[1]) for t in transactions]
        latency.extend(delays)
        jitter.extend(abs(a - b) for a, b in zip(delays, delays[1:]))
    return {"latency_s": summarize(latency), "jitter_s": summarize(jitter)}


def sla_value(stats, metric, percentile=95):
    value = stats[metric][f"p{percentile}"]
    # Compatibilidade com a política anterior para janelas sem amostras.
    # O percentil bruto continua nulo; perda é avaliada separadamente.
    if value is None:
        return 2.0 if metric == "latency_s" else 0.0
    return value
