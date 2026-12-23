"""Pareamento de trajetórias publicadas para análise offline."""

import json
from collections import defaultdict
from pathlib import Path


def index_runs(root):
    """(id, repeticao) -> dict com 'A0' (pasta) e 'AD' (lista de (policy, pasta))."""
    idx = defaultdict(lambda: {"A0": None, "AD": []})
    for manifest in sorted(Path(root).glob("**/pronto/manifest.json")):
        try:
            meta = json.loads(manifest.read_text(encoding="utf8"))
        except (OSError, ValueError):
            continue
        sid = meta["scenario"]["id"]
        rep = meta.get("repetition", 0)
        variant = meta.get("variant")
        slot = idx[(sid, rep)]
        if variant == "A0":
            slot["A0"] = manifest.parent
        elif variant == "AD":
            slot["AD"].append((meta.get("policy", "?"), manifest.parent))
    return idx
