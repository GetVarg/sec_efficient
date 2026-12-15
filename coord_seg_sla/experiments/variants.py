"""Avaliação de registros previamente medidos na mesma máquina."""

from collections import defaultdict
from coord_seg_sla.metrics.metrics import paired_areas
from coord_seg_sla.core.sla import excess, load_classes


def victims(truth):
    value = truth["victim"]
    if isinstance(value, list):
        return set(value)
    return {value} if value is not None else set()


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
        if any(other["scenario"] != meta["scenario"] for other, _ in variants.values()):
            raise ValueError("Configuração do cenário difere entre variantes")
        if variants["0D"][0].get("policy") != meta.get("policy"):
            raise ValueError("AD e 0D precisam da mesma política")
        a0 = variants["A0"][1]
        grid = [(r.step, r.duration_s) for r in ad]
        if any(
            [(r.step, r.duration_s) for r in rows] != grid
            for _, rows in variants.values()
        ):
            raise ValueError("Janelas das variantes incompatíveis")
        for i, (group, thr) in enumerate(sorted(meta["scenario"]["classes"].items())):
            cls = thr["sla_class"]   # thr é o limiar calibrado do serviço (dict)

            def series(rows, thr=thr):
                return [
                    max(
                        excess(r.observation.kpi[i][idx], thr[limit])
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
                    if (group in victims(r.ground_truth)) == targeted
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
