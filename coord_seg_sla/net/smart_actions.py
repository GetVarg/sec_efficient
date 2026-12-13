"""Tradução das ações gravadas pelo SMART para a interface por entidade."""

from coord_seg_sla.core.types import Action


def translate(text, groups, controlled_links):
    """Recebe os pares (src,dst) na ordem dos enlaces da observação."""
    names = sorted(groups)
    if text in ("NOTHING", "NO_ACTION"):
        return Action(None, "NOTHING")
    parts = text.split(":")
    if len(parts) == 4 and parts[0] == "bw" and parts[3] in ("0", "1"):
        endpoints = (parts[1], parts[2])
        for i, pair in enumerate(controlled_links):
            if tuple(pair) in (endpoints, endpoints[::-1]):
                return Action(
                    len(names) + i, "bw_increase" if parts[3] == "1" else "bw_decrease"
                )
    if (
        len(parts) == 4
        and parts[0] == "redirect"
        and parts[2] == "through"
        and parts[3] in names
    ):
        for i, g in enumerate(names):
            if parts[1] in groups[g]:
                return Action(i, "redirect:" + parts[3])
    raise ValueError(f"Ação SMART sem entidade correspondente: {text}")
