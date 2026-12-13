from collections import Counter
from math import isfinite


def violations(values, durations, recovery_s):
    """Pico, integral, duração total, episódios, maior duração e TTR desde cada início.

    O TTR termina no início do primeiro período conforme que dura pelo menos W.
    Um episódio ainda sem recuperação sustentada recebe None.
    """
    if (
        len(values) != len(durations)
        or not values
        or not isfinite(recovery_s)
        or recovery_s <= 0
    ):
        raise ValueError("Série vazia, desalinhada ou janela inválida")
    start = elapsed = longest = span = area = duration = clear = 0.0
    pending, recovery = [], []
    for value, dt in zip(values, durations):
        if not isfinite(value) or value < 0 or not isfinite(dt) or dt <= 0:
            raise ValueError("Excesso ou duração inválida")
        if value > 0:
            if span == 0:
                pending.append((len(recovery), elapsed))
                recovery.append(None)
            span += dt
            duration += dt
            area += dt * value
            longest = max(longest, span)
            clear = 0.0
        else:
            if clear == 0:
                start = elapsed
            span = 0.0
            clear += dt
            if clear >= recovery_s:
                for i, onset in pending:
                    recovery[i] = start - onset
                pending.clear()
        elapsed += dt
    return dict(
        P=max(values),
        A=area,
        D=duration,
        N=len(recovery),
        L=longest,
        TTR=recovery,
        compliance=1 - duration / elapsed,
    )


def paired_areas(ad, a0, durations):
    """Integra a diferença positiva em cada direção para um grupo pareado."""
    if not len(ad) == len(a0) == len(durations):
        raise ValueError("Janelas desalinhadas")
    induced = avoided = 0.0
    for a, b, dt in zip(ad, a0, durations):
        if min(a, b) < 0 or dt <= 0 or not all(map(isfinite, (a, b, dt))):
            raise ValueError("Amostra inválida")
        induced += max(0, a - b) * dt
        avoided += max(0, b - a) * dt
    return dict(A_ind=induced, A_evit=avoided)


def detection(flags, labels, durations):
    """Conta TP/FP/TN/FN por janela e atraso até a janela do primeiro alerta por evento."""
    if not len(flags) == len(labels) == len(durations):
        raise ValueError("Janelas desalinhadas")
    counts = dict(tp=0, fp=0, tn=0, fn=0)
    delays, elapsed, onset = [], 0.0, None
    for flag, label, dt in zip(flags, labels, durations):
        if flag not in (0, 1) or label not in (0, 1) or not isfinite(dt) or dt <= 0:
            raise ValueError("Rótulo ou duração inválida")
        counts[("tn", "fp", "fn", "tp")[2 * label + flag]] += 1
        if label and onset is None:
            onset = elapsed
            delays.append(None)
        if flag and label and delays[-1] is None:
            delays[-1] = elapsed - onset
        if not label:
            onset = None
        elapsed += dt
    return dict(counts, delay_s=delays)


def containment(records):
    """Soma pacotes de origens rotuladas entregues ao servidor."""
    return sum(
        host["delivered_packets"]
        for r in records
        for host in r.ground_truth["attacker_metrics"].values()
    )


def cost(records):
    """Integra capacidade e réplicas no tempo e conta intervenções por classe."""
    counts = Counter()
    bandwidth = replicas = ineffective = interruptions = 0
    for r in records:
        bandwidth += sum(r.resources["bandwidth_mbps"].values()) * r.duration_s
        replicas += sum(r.resources["replicas"].values()) * r.duration_s
        if r.action_class != "nada":
            counts[r.action_class] += 1
            ineffective += not r.resources["effective"]
            interruptions += r.variant == "0D" and r.action_class == "contencao"
    return dict(
        mbps_seconds=bandwidth,
        replica_seconds=replicas,
        classes=dict(counts),
        ineffective=ineffective,
        interruptions=interruptions,
    )
