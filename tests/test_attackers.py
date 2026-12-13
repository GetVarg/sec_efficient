import random
from coord_seg_sla.net.attackers_remtd import TargetSelector


def test_perfis():
    svc = ["s101", "s102", "s103"]
    assert TargetSelector("MC", svc).choose({s: 0.1 for s in svc}) == set(svc)
    sc = TargetSelector("SC", svc)
    assert sc.choose({"s101": 0.1, "s102": 0.9, "s103": 0.2}) == {"s102"}
    assert sc.choose({"s101": 0.9, "s102": 0.0, "s103": 0.0}) == {"s102"}
    sv = TargetSelector("SV", svc)
    assert sv.choose({"s101": 0.1, "s102": 0.9, "s103": 0.2}) == {"s102"}
    assert sv.choose({"s101": 0.9, "s102": 0.1, "s103": 0.2}) == {"s101"}