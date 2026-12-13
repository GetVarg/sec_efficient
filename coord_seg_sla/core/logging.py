import csv
import hashlib
import json
import tempfile
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path


@contextmanager
def atomic_folder(destination):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.TemporaryDirectory(
        prefix=".pending-", dir=destination.parent
    ) as stage:
        yield Path(stage)
        Path(stage).rename(destination)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def write_steps(path, records):
    writer = None
    with path.open("x", newline="", encoding="utf8") as stream:
        for record in records:
            row = asdict(record)
            if writer is None:
                writer = csv.DictWriter(stream, fieldnames=row)
                writer.writeheader()
            writer.writerow(
                {
                    k: json.dumps(v, allow_nan=False)
                    if isinstance(v, (dict, list))
                    else v
                    for k, v in row.items()
                }
            )
        if writer is None:
            raise ValueError("Episódio vazio")
