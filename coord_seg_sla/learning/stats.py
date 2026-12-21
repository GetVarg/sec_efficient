"""Bootstrap sobre cenários para comparar políticas e iterações com poucos dados.

A unidade de reamostragem é o CENÁRIO: cada valor da lista é o resultado de um
cenário (por exemplo, o retorno relativo ao A0). Para comparar duas políticas ou
duas iterações, os valores devem estar pareados pelo mesmo cenário.
"""

import numpy as np


def bootstrap_interval(values, *, resamples=10_000, confidence=0.95, seed=0):
    """Média e intervalo percentil da média, reamostrando os cenários com reposição."""
    values = np.asarray(values, dtype=float)
    if values.ndim != 1 or not len(values) or not np.isfinite(values).all():
        raise ValueError("É preciso uma lista não vazia de valores finitos, um por cenário")
    if not 0 < confidence < 1 or resamples < 1:
        raise ValueError("Parâmetros de bootstrap inválidos")
    rng = np.random.default_rng(seed)
    means = np.empty(resamples)
    for start in range(0, resamples, 1000):  # em blocos, para limitar a memória
        stop = min(start + 1000, resamples)
        picks = rng.integers(0, len(values), size=(stop - start, len(values)))
        means[start:stop] = values[picks].mean(axis=1)
    tail = (1 - confidence) / 2
    low, high = np.quantile(means, [tail, 1 - tail])
    return {"mean": float(values.mean()), "low": float(low), "high": float(high), "n": len(values)}


def paired_difference(first, second, **options):
    """Diferença média pareada first - second por cenário, com o intervalo de bootstrap."""
    first, second = np.asarray(first, dtype=float), np.asarray(second, dtype=float)
    if first.shape != second.shape:
        raise ValueError("As duas listas devem ter um valor por cenário, na mesma ordem")
    result = bootstrap_interval(first - second, **options)
    result["significant"] = result["low"] > 0 or result["high"] < 0
    return result


def improved(new, old, **options):
    """True quando `new` supera `old`: diferença média positiva e intervalo que exclui zero."""
    result = paired_difference(new, old, **options)
    return result["mean"] > 0 and result["low"] > 0
