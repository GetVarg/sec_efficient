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


class CapturaContinua:
    """Um dumpcap ligado o episódio inteiro; cada janela é RECORTADA pelo horário dos pacotes.

    Por que: abrir e fechar o dumpcap a cada janela custa ~2 + ~3 s nas topologias grandes e, pior, a
    captura da janela acabava cobrindo mais que a janela (a abertura interface por interface e os ~3 s de
    fechamento, com tráfego e ataque correndo) — quanto mais, conforme o tamanho da rede e a máquina.
    Aqui a captura da janela tem exatamente os pacotes com carimbo em [t0, t1), o mesmo intervalo da sonda.

    O dumpcap escreve em um pipe (sem o buffer de arquivo: cada pacote sai na hora); uma thread só junta
    os bytes. No recorte, os blocos são lidos uma vez: os de antes de t0 (intervalo entre janelas) são
    descartados sem cópia, os da janela vão para um pcapng curto (cabeçalho original + blocos originais,
    byte a byte) e os depois de t1 ficam para a próxima janela. Espera-se aparecer um pacote com carimbo
    ≥ t1 + `margem` (carimbos de interfaces diferentes chegam um pouco fora de ordem).
    """

    SHB, IDB, EPB, SPB, OPB = 0x0A0D0D0A, 1, 6, 3, 2

    def __init__(self, interfaces, inicio_max=None):
        import struct
        import threading
        self._struct = struct
        self.interfaces = list(interfaces)
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._fim = False
        self._endian = "<"
        self._cabecalho = bytearray()          # SHB + IDBs, na ordem original
        self._tsresol = []                     # por interface
        self._pendentes = []                   # (carimbo, bloco) com carimbo ≥ t1 do último recorte
        self.maior = None                      # maior carimbo visto
        args = ["dumpcap", "-q", "-w", "-"]
        for interface in self.interfaces:
            args.extend(["-i", interface])
        # stderr num arquivo (não num pipe): num episódio longo, um pipe cheio de avisos travaria o dumpcap
        self._err = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=self._err)
        self._leitor = threading.Thread(target=self._ler, daemon=True)
        self._leitor.start()
        deadline = time.monotonic() + (inicio_max or min(90, 8 + 0.5 * len(self.interfaces)))
        while True:
            terminou = self.proc.poll() is not None and self._fim
            self._analisar([])
            if len(self._tsresol) >= len(self.interfaces):
                break
            if terminou:
                self._err.seek(0)
                raise RuntimeError(self._err.read().decode() or "dumpcap terminou")
            if time.monotonic() >= deadline:
                self.parar()
                raise TimeoutError("dumpcap nao iniciou a captura contínua")
            time.sleep(0.05)

    def _ler(self):
        saida = self.proc.stdout
        while True:
            pedaco = saida.read1(1 << 20)
            if not pedaco:
                break
            with self._lock:
                self._buf += pedaco
        self._fim = True

    def _tsresol_de(self, corpo):
        tsresol, i = 10 ** 6, 0
        while i + 4 <= len(corpo):
            codigo, tam = self._struct.unpack_from(self._endian + "HH", corpo, i)
            i += 4
            if codigo == 0:
                break
            if codigo == 9 and tam == 1:
                v = corpo[i]
                tsresol = (2 if v & 128 else 10) ** (v & 127)
            i += tam + (-tam) % 4
        return tsresol

    def _analisar(self, saida, t0=None, t1=None):
        """Lê os blocos completos do buffer. Com t0/t1, separa os pacotes da janela em `saida`."""
        st = self._struct
        with self._lock:
            dados = bytes(self._buf)
        i, n, consumido = 0, len(dados), 0
        while i + 12 <= n:
            tipo = st.unpack_from("<I", dados, i)[0]
            if tipo == self.SHB:
                magic = dados[i + 8:i + 12]
                self._endian = "<" if magic == b"\x4d\x3c\x2b\x1a" else ">"
            else:
                tipo = st.unpack_from(self._endian + "I", dados, i)[0]
            tam = st.unpack_from(self._endian + "I", dados, i + 4)[0]
            if tam < 12 or i + tam > n:
                break                                # bloco ainda incompleto: fica para a próxima leitura
            if tipo in (self.SHB, self.IDB):
                if tipo == self.SHB and self._tsresol:
                    raise RuntimeError("captura contínua: nova seção no meio do arquivo")
                self._cabecalho += dados[i:i + tam]
                if tipo == self.IDB:
                    self._tsresol.append(self._tsresol_de(dados[i + 16:i + tam - 4]))
            elif tipo == self.EPB:
                if t1 is None:
                    break                            # só o cabeçalho: os pacotes ficam para o recorte
                intid, alto, baixo = st.unpack_from(self._endian + "3I", dados, i + 8)
                ts = ((alto << 32) + baixo) / self._tsresol[intid]
                if self.maior is None or ts > self.maior:
                    self.maior = ts
                if t1 is not None:
                    if ts >= t1:
                        self._pendentes.append((ts, dados[i:i + tam]))
                    elif ts >= t0:
                        saida.append(dados[i:i + tam])
            elif tipo in (self.SPB, self.OPB):
                raise RuntimeError("captura contínua: bloco sem carimbo (SPB/OPB) não suportado")
            i += tam
            consumido = i
        if consumido:                                 # o que já foi lido sai do buffer
            with self._lock:
                del self._buf[:consumido]
        return consumido

    def recortar(self, t0, t1, destino, margem=0.2, espera_max=3.0):
        """Grava em `destino` (pcapng) os pacotes com carimbo em [t0, t1); devolve quantos."""
        saida = []
        anteriores, self._pendentes = self._pendentes, []
        for ts, bloco in anteriores:                  # sobraram do recorte anterior (carimbo ≥ t1 dele)
            if ts >= t1:
                self._pendentes.append((ts, bloco))
            elif ts >= t0:
                saida.append(bloco)
        limite = time.monotonic() + espera_max
        while True:
            self._analisar(saida, t0, t1)
            if (self.maior is not None and self.maior >= t1 + margem) or time.monotonic() > limite:
                break
            if self.proc.poll() is not None and self._fim:
                self._analisar(saida, t0, t1)
                break
            time.sleep(0.02)
        if not saida and self.proc.poll() is not None:
            self._err.seek(0)
            raise RuntimeError("dumpcap da captura contínua morreu: " + self._err.read().decode()[-500:])
        with open(destino, "wb") as f:
            f.write(bytes(self._cabecalho))
            for bloco in saida:
                f.write(bloco)
        return len(saida)

    def parar(self):
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGINT)
            try:
                self.proc.wait(timeout=max(15, len(self.interfaces)))
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self._leitor.join(timeout=5)
