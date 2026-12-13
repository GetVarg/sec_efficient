import math
from statistics import mean


# Origem: SMART/reinforcement/Environment.py::calculate_reward @ 756d92fe0cb01a6fb96872722106b28ac82341dc — modificado: sim; ver docs/ORIGENS.md
class SmartReward:
    """Reúne as parcelas de latência e jitter e a penalidade de recursos do SMART."""

    def __init__(self):
        self.previous = {"latency_s": 0.0, "jitter_s": 0.0}
        self.idle = 0

    # Origem: SMART/reinforcement/Environment.py::calculate_latency_reward e calculate_jitter_reward @ 756d92fe0cb01a6fb96872722106b28ac82341dc — modificado: sim; ver docs/ORIGENS.md
    def evaluate(
        self, legitimate, idle, effective, bandwidth_added=0.0, path_added=0.0
    ):
        self.idle = self.idle + 1 if idle else 0
        score = 0.0
        terminal = False
        for key, previous in self.previous.items():
            value = mean(host[key] for host in legitimate)
            if value >= 2.5 or value <= 0.0002:
                score += -3 if value >= 2.5 else 3
                terminal = True
            elif self.idle > 5:
                score -= 0.5
            elif not effective:
                score -= 1
            else:
                value = 0.2 * previous + 0.8 * value
                delta = previous - value
                score += math.copysign(math.log2(1 + abs(delta)), delta)
            self.previous[key] = value
        return score if terminal else score - bandwidth_added - 0.3 * path_added
