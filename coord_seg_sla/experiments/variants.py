"""Avaliação de registros previamente medidos na mesma máquina."""

from collections import defaultdict
from coord_seg_sla.metrics.metrics import paired_areas
from coord_seg_sla.core.sla import excess, load_classes


def compare(runs):
    """Pareia AD/A0 por cenário, repetição, relógio e máquina antes de integrar."""
    pairs = defaultdict(dict)
    for meta, rows in runs:
        key = meta["scenario"]["id"], meta["repetition"], meta["machine"]
        variant = meta["variant"]
        if variant in pairs[key]:
            raise ValueError("Variante duplicada")
        pairs[key][variant] = (meta, list(rows))
    results = []
    classes = load_classes()
    for key, variants in pairs.items():
        if set(variants) != {"AD", "A0", "0D", "00"}:
            raise ValueError("Pareamento incompleto")
        meta, ad = variants["AD"]
        a0 = variants["A0"][1]
        grid = [(r.step, r.duration_s) for r in ad]
        if any(
            [(r.step, r.duration_s) for r in rows] != grid
            for _, rows in variants.values()
        ):
            raise ValueError("Janelas das variantes incompatíveis")
        for i, (group, cls) in enumerate(sorted(meta["scenario"]["classes"].items())):

            def series(rows):
                return [
                    max(
                        excess(r.observation.kpi[i][idx], classes[cls][limit])
                        for idx, limit in [
                            (2, "tolerable_latency_s"),
                            (6, "tolerable_jitter_s"),
                        ]
                    )
                    for r in rows
                ]

            one, two = series(ad), series(a0)
            for targeted in (False, True):
                slots = [
                    t
                    for t, r in enumerate(a0)
                    if (group == r.ground_truth["victim"]) == targeted
                ]
                areas = paired_areas(
                    [one[t] for t in slots],
                    [two[t] for t in slots],
                    [ad[t].duration_s for t in slots],
                )
                results.append(
                    dict(
                        pair=key, group=group, sla_class=cls, attacked=targeted, **areas
                    )
                )
    return results
