from contextlib import contextmanager
import os
import shutil
import signal
import subprocess
import tempfile
import time


@contextmanager
def capture(path, interfaces):
    """Captura em /tmp (sempre gravável) e move para `path` ao final.

    Evita o problema de o dumpcap largar privilégios e não conseguir escrever
    na pasta do run (criada pelo root). O arquivo final fica em `path`.
    """
    fd, tmp = tempfile.mkstemp(suffix=".pcapng", dir="/tmp")
    os.close(fd)
    os.unlink(tmp)
    args = ["dumpcap", "-q", "-w", tmp]
    for interface in interfaces:
        args.extend(["-i", interface])
    proc = subprocess.Popen(args, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + min(90, 8 + 0.5 * len(interfaces))  # dumpcap abre cada interface antes de gravar o cabeçalho
        while not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
            if proc.poll() is not None:
                raise RuntimeError(proc.stderr.read().decode())
            if time.monotonic() >= deadline:
                raise TimeoutError("dumpcap nao iniciou a captura")
            time.sleep(0.05)
        yield
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                # o fechamento do dumpcap escala com o nº de interfaces; damos folga.
                # (um salto do relógio pós-suspensão também cairia aqui)
                proc.wait(timeout=max(15, len(interfaces)))
            except subprocess.TimeoutExpired:
                # nunca derruba a simulação: mata à força e segue com o que capturou
                proc.kill()
                proc.wait()
        if os.path.exists(tmp) and os.path.getsize(tmp) > 0:
            shutil.move(tmp, str(path))
        else:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise RuntimeError(
                (proc.stderr.read().decode() or "dumpcap nao gerou captura").strip()
            )
