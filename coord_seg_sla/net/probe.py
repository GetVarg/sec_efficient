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
    max_children = 8          # limita threads concorrentes

    def process_request(self, request, client_address):
        if len(self._threads) >= self.max_children:
            try:
                request.close()
            except Exception:
                pass
            return
        super().process_request(request, client_address)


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


if __name__ == "__main__":
    role, addr, value = sys.argv[1:4]
    if role == "server":
        server = LimitedThreadingTCPServer((addr, int(value)), Handler)
        server.server_name = sys.argv[4]
        print("pronto", flush=True)
        server.serve_forever()
    else:
        print(json.dumps(measure(addr, float(value))))
