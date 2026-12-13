from contextlib import contextmanager
import signal
import subprocess
import time


@contextmanager
def capture(path, interfaces):
    args = ["dumpcap", "-q", "-w", str(path)]
    for interface in interfaces:
        args.extend(["-i", interface])
    proc = subprocess.Popen(args, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 8
        while not path.exists() or path.stat().st_size == 0:
            if proc.poll() is not None:
                raise RuntimeError(proc.stderr.read().decode())
            if time.monotonic() >= deadline:
                raise TimeoutError("dumpcap não iniciou a captura")
            time.sleep(0.05)
        yield
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=10)
        if proc.returncode:
            raise RuntimeError(proc.stderr.read().decode())
