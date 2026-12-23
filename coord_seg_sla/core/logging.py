import csv
import hashlib
import json
import os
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
        # a simulação roda sob sudo, então o diretório sai do root com modo 700;
        # deixa legível sem sudo para o rsync entre máquinas e o merge
        os.chmod(destination, 0o755)
        for child in destination.iterdir():
            os.chmod(child, 0o644 if child.is_file() else 0o755)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


STEP_SCHEMA = 3


def write_steps(path, records, *, schema=None):
    writer = None
    with path.open("x", newline="", encoding="utf8") as stream:
        for record in records:
            row = asdict(record)
            if schema == STEP_SCHEMA:
                if not record.valid_actions or record.action.catalog_entry() not in record.valid_actions:
                    raise ValueError("Ação escolhida ausente do catálogo pré-decisão")
                del row["reward"]
            elif record.valid_actions is None:
                del row["valid_actions"]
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
