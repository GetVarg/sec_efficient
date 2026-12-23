"""Envia à central os registros publicados de um cenário por SSH de saída."""
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory


def export_results(folders, destination):
    # O processo de coleta pode ser root; a chave e known_hosts são do operador.
    user = os.environ.get("SUDO_USER")
    if os.geteuid() == 0 and user and user != "root":
        subprocess.run(["sudo", "-Hu", user, "--", sys.executable, "-m",
                        "scripts.export_results", destination, *map(str, folders)], check=True)
        return
    if ":" not in destination or destination.startswith("-"):
        raise ValueError("Destino esperado: usuario@central:/diretorio")
    with TemporaryDirectory() as tmp:
        archives = []
        for folder in folders:
            folder = Path(folder)
            run = folder.parent.name
            archive = Path(tmp) / (run + ".tar")
            with tarfile.open(archive, "w") as tar:
                for name in ("manifest.json", "steps.csv"):
                    tar.add(folder / name, arcname=f"{run}/pronto/{name}", recursive=False)
            archives.append(str(archive))
        key = shlex.quote(str(Path.home() / ".ssh/id_fila"))
        transport = f"ssh -o BatchMode=yes -o IdentitiesOnly=yes -i {key}"
        subprocess.run(["rsync", "--checksum", "--protect-args", "-e", transport,
                        "--", *archives, destination.rstrip("/") + "/"], check=True)


if __name__ == "__main__":
    export_results(sys.argv[2:], sys.argv[1])
