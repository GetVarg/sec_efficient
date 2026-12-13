import hashlib
import json

RANGES = {"train": (0, 99999), "validation": (100000, 100999), "test": (200000, 200999)}


def derive_seed(*parts):
    raw = json.dumps(parts, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return int.from_bytes(hashlib.sha256(raw.encode()).digest()[:8], "big")
