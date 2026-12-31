"""Sondas TCP legítimas de baixa frequência, executadas no namespace do cliente."""

import json
import statistics
import sys
import time
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingTCPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        time.sleep(0.2)  # simula backend lento; acumula conexões sob ataque
        body = (self.server.server_name + "\n").encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class LimitedThreadingTCPServer(ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 32   # backlog baixo: enche rápido sob SYN flood



def measure(ip, seconds):
    import http.client

    end = time.monotonic() + seconds
    delays, replies, total = [], {}, 0
    timestamps = []
    attempts = failures = 0
    while time.monotonic() < end:
        attempts += 1
        start = time.monotonic()
        conn = None
        try:
            conn = http.client.HTTPConnection(ip, 80, timeout=2)
            conn.request("GET", "/")
            reply = conn.getresponse()
            body = reply.read()
            if reply.status != 200:
                raise RuntimeError("Resposta HTTP inesperada")
            backend = body.decode().strip()
            replies[backend] = replies.get(backend, 0) + 1
            total += len(body)
            delays.append(time.monotonic() - start)
            timestamps.append(time.monotonic())
        except Exception:
            failures += 1
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        time.sleep(min(0.2, max(0, end - time.monotonic())))
    changes = [abs(a - b) for a, b in zip(delays, delays[1:])]
    loss = failures / attempts if attempts else 0.0
    return dict(
        latency_s=statistics.mean(delays) if delays else 2.0,
        jitter_s=statistics.mean(changes) if changes else 0.0,
        throughput_bps=8 * total / seconds,
        loss=loss,
        replies=replies,
        transactions=list(zip(timestamps, delays)),
    )


# --------------------------------------------------------------------------------------
# Sonda contínua (probe_mode: persistent). Mesmo padrão de pedidos do `measure` acima —
# um pedido por vez, pausa de 0,2 s, timeout de 2 s —, mas o processo é aberto UMA vez por
# episódio em vez de a cada janela. Só pergunta enquanto o arquivo de controle tiver o IP do
# serviço (o ambiente escreve no início da janela e esvazia no fim), então a carga no servidor
# é a mesma de hoje. Cada pedido vira duas linhas JSON no log (início e fim), com horário do
# relógio monotônico do sistema — o mesmo que o ambiente usa para delimitar a janela.
# --------------------------------------------------------------------------------------
def stream(ctl, log, pause=0.2, timeout=2.0, poll=0.02, port=80):
    import http.client
    from pathlib import Path

    ctl = Path(ctl)
    k = 0
    with open(log, "a", buffering=1, encoding="utf8") as out:
        out.write(json.dumps({"ev": "ready", "t": time.monotonic()}) + "\n")
        while True:
            try:
                ip = ctl.read_text(encoding="utf8").strip()
            except FileNotFoundError:
                return                      # controle removido: fim do episódio
            if not ip:
                time.sleep(poll)
                continue
            k += 1
            start = time.monotonic()
            out.write(json.dumps({"ev": "start", "id": k, "t": start}) + "\n")
            ok, body, conn = False, b"", None
            try:
                conn = http.client.HTTPConnection(ip, port, timeout=timeout)
                conn.request("GET", "/")
                reply = conn.getresponse()
                body = reply.read()
                ok = reply.status == 200
            except Exception:
                ok = False
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
            end = time.monotonic()
            out.write(json.dumps({"ev": "end", "id": k, "t": end, "ok": ok, "delay": end - start,
                                  "bytes": len(body) if ok else 0,
                                  "backend": body.decode(errors="replace").strip() if ok else None}) + "\n")
            time.sleep(pause)


def ler_log(texto):
    """Linhas completas do log da sonda contínua → ({id: início}, {id: registro de fim})."""
    inicios, fins = {}, {}
    for linha in texto.split("\n")[:-1]:     # a última pode estar pela metade
        try:
            r = json.loads(linha)
        except ValueError:
            continue
        if r.get("ev") == "start":
            inicios[r["id"]] = r["t"]
        elif r.get("ev") == "end":
            fins[r["id"]] = r
    return inicios, fins


def pendentes(inicios, fins, t0, t1):
    """Pedidos começados na janela [t0, t1) que ainda não terminaram."""
    return [i for i, t in inicios.items() if t0 <= t < t1 and i not in fins]


def resumir_janela(inicios, fins, t0, t1, seconds):
    """Mesmo dicionário do `measure`, com os pedidos COMEÇADOS dentro da janela [t0, t1).

    Igual à sonda por janela: conta cada tentativa; falha (timeout/erro) entra na perda;
    latência = média dos pedidos bem-sucedidos (2,0 s se nenhum); jitter = média das
    diferenças entre latências consecutivas. Pedido sem registro de fim conta como falha.
    """
    ids = sorted((i for i, t in inicios.items() if t0 <= t < t1), key=lambda i: inicios[i])
    delays, stamps, replies, total, failures = [], [], {}, 0, 0
    for i in ids:
        r = fins.get(i)
        if r is None or not r.get("ok"):
            failures += 1
            continue
        delays.append(float(r["delay"]))
        stamps.append(float(r["t"]))
        total += int(r.get("bytes") or 0)
        b = r.get("backend")
        replies[b] = replies.get(b, 0) + 1
    changes = [abs(a - b) for a, b in zip(delays, delays[1:])]
    return dict(
        latency_s=statistics.mean(delays) if delays else 2.0,
        jitter_s=statistics.mean(changes) if changes else 0.0,
        throughput_bps=8 * total / seconds,
        loss=failures / len(ids) if ids else 0.0,
        replies=replies,
        transactions=list(zip(stamps, delays)),
    )


if __name__ == "__main__":
    role, addr, value = sys.argv[1:4]
    if role == "server":
        server = LimitedThreadingTCPServer((addr, int(value)), Handler)
        server.server_name = sys.argv[4]
        print("pronto", flush=True)
        server.serve_forever()
    elif role == "stream":                    # probe.py stream <controle> <log> [porta]
        stream(addr, value, port=int(sys.argv[4]) if len(sys.argv) > 4 else 80)
    else:
        print(json.dumps(measure(addr, float(value))))
