"""Leitura rápida das capturas da janela, com resultado IDÊNTICO ao caminho do scapy.

O gargalo do processamento entre janelas é o scapy dissecar TODOS os pacotes das capturas — inclusive
centenas de milhares de pacotes do flood e o tráfego UDP legítimo, que não entram em nenhuma conta das
métricas (a calculadora do SMART só usa TCP). Aqui o pcapng é percorrido em Python puro (struct), lendo
só o cabeçalho de cada pacote; o scapy só disseca os pacotes que interessam (TCP/ICMP com origem ou
destino num cliente medido). Os pacotes dissecados recebem o mesmo
`time` que o scapy daria (EDecimal(ts)/tsresol) e passam pelo MESMO código de `read_kpis` e pela mesma
calculadora do SMART. A contagem de pacotes do atacante (`count_from`) sai na mesma passada.

Garantia de igualdade: a origem do tempo é o menor carimbo entre TODOS os pacotes (como no original), a
ordem relativa dos pacotes é a mesma (ordenação estável) e qualquer coisa fora do caso simples (pcap
clássico, blocos SPB/OPB, quadros que não são Ethernet, VLAN) cai no caminho antigo do scapy para o
arquivo inteiro. `scripts/validar_processamento.py` compara os dois caminhos em capturas reais.
"""
import socket
import struct

try:
    from scapy.utils import EDecimal          # o tipo que o scapy usa no carimbo do pcapng
except ImportError:                            # scapy antigo
    from decimal import Decimal as EDecimal

SHB, IDB, SPB, NRB, ISB, EPB, OPB = 0x0A0D0D0A, 1, 3, 4, 5, 6, 2
ETH_IPV4 = b"\x08\x00"
VLANS = (b"\x81\x00", b"\x88\xa8", b"\x91\x00")


class NaoSuportado(Exception):
    """Formato fora do caso simples: usar o caminho do scapy."""


def _opcoes_tsresol(corpo, endian):
    """tsresol da IDB (opção 9); padrão 10^6, como no scapy."""
    tsresol, i = 10 ** 6, 0
    while i + 4 <= len(corpo):
        codigo, tam = struct.unpack_from(endian + "HH", corpo, i)
        i += 4
        if codigo == 0:
            break
        valor = corpo[i:i + tam]
        if codigo == 9 and tam == 1:
            v = valor[0]
            tsresol = (2 if v & 128 else 10) ** (v & 127)
        i += tam + (-tam) % 4
    return tsresol


PROTOS_USADOS = (1, 6)   # TCP (as três métricas do SMART só olham TCP) e ICMP (por garantia; são poucos)


def varrer(caminho, ips_relevantes, ips_contar=(), protos=None):
    """Percorre o pcapng. Devolve (total, menor_tempo, relevantes, contagem):

    total: nº de pacotes; menor_tempo: menor carimbo (EDecimal) ou None; relevantes: [(tempo, bytes)] dos
    quadros IPv4 com origem ou destino em `ips_relevantes` (str) — e, se `protos`, só desses protocolos IP —,
    na ordem do arquivo; contagem: {ip: nº de pacotes IPv4 com essa ORIGEM} para `ips_contar`.

    Só os quadros relevantes são copiados e ganham carimbo EDecimal; o menor carimbo é achado em inteiros
    (a/ra < b/rb ⇔ a·rb < b·ra), o que dá o mesmo valor que comparar os EDecimal."""
    rel = {socket.inet_aton(ip) for ip in ips_relevantes}
    cont = {socket.inet_aton(ip): 0 for ip in ips_contar}
    with open(caminho, "rb") as f:
        dados = f.read()
    if len(dados) < 12 or struct.unpack_from("<I", dados, 0)[0] != SHB:
        raise NaoSuportado("não é pcapng")
    endian, interfaces = "<", []
    total, menor_ts, menor_res, relevantes = 0, None, 1, []
    epb = struct.Struct("<5I")
    i, n = 0, len(dados)
    while i + 12 <= n:
        if struct.unpack_from("<I", dados, i)[0] == SHB:      # 0x0A0D0D0A é o mesmo nas duas ordens
            magic = dados[i + 8:i + 12]
            endian = "<" if magic == b"\x4d\x3c\x2b\x1a" else ">" if magic == b"\x1a\x2b\x3c\x4d" else None
            if endian is None:
                raise NaoSuportado("SHB com ordem de bytes inválida")
            epb = struct.Struct(endian + "5I")
            interfaces = []
            tipo = SHB
        else:
            tipo = struct.unpack_from(endian + "I", dados, i)[0]
        tam = struct.unpack_from(endian + "I", dados, i + 4)[0]
        if tam < 12 or i + tam > n:
            break                                   # bloco truncado no fim (captura interrompida)
        if tipo == EPB:
            intid, alto, baixo, caplen, _ = epb.unpack_from(dados, i + 8)
            if intid >= len(interfaces):
                raise NaoSuportado("EPB de interface desconhecida")
            linktype, tsresol = interfaces[intid]
            if linktype != 1:
                raise NaoSuportado("quadro que não é Ethernet")
            ts = (alto << 32) + baixo
            total += 1
            if menor_ts is None or ts * menor_res < menor_ts * tsresol:
                menor_ts, menor_res = ts, tsresol
            q = i + 28                                  # início do quadro
            etype = dados[q + 12:q + 14]
            if etype == ETH_IPV4 and caplen >= 34:
                src = dados[q + 26:q + 30]
                if src in cont:
                    cont[src] += 1
                if (src in rel or dados[q + 30:q + 34] in rel) and (protos is None or dados[q + 23] in protos):
                    relevantes.append((EDecimal(ts) / tsresol, dados[q:q + caplen]))
            elif etype in VLANS:
                raise NaoSuportado("VLAN")
        elif tipo == IDB:
            linktype = struct.unpack_from(endian + "H", dados, i + 8)[0]
            interfaces.append((linktype, _opcoes_tsresol(dados[i + 16:i + tam - 4], endian)))
        elif tipo in (SPB, OPB):
            raise NaoSuportado("bloco de pacote sem carimbo completo")
        i += tam
    menor = None if menor_ts is None else EDecimal(menor_ts) / menor_res
    return total, menor, relevantes, {socket.inet_ntoa(k): v for k, v in cont.items()}


class _TCP:
    __slots__ = ("sport", "dport", "seq", "ack")

    def __init__(self, sport, dport, seq, ack):
        self.sport, self.dport, self.seq, self.ack = sport, dport, seq, ack


class Quadro:
    """Pacote leve: só o que a calculadora do SMART e o `read_kpis` leem de um pacote — `time`,
    `IP in p`, `TCP in p`, `p[IP].src/.dst`, `p[IP].payload.sport/.dport/.seq/.ack` e `len(p)` —,
    tirado direto dos bytes do quadro, sem dissecar com o scapy. `de_bytes` devolve None para qualquer
    quadro fora do caso simples (aí ele é dissecado pelo scapy, como antes)."""
    __slots__ = ("time", "_n", "src", "dst", "payload")

    @classmethod
    def de_bytes(cls, tempo, q):
        if len(q) < 34 or q[12:14] != ETH_IPV4 or q[14] >> 4 != 4:
            return None
        ihl = (q[14] & 0x0F) * 4
        ip_len = struct.unpack_from("!H", q, 16)[0]
        if ihl < 20 or ip_len < ihl or 14 + ip_len > len(q):
            return None
        p = cls()
        p.time, p._n = tempo, len(q)
        p.src, p.dst = socket.inet_ntoa(q[26:30]), socket.inet_ntoa(q[30:34])
        proto, frag = q[23], ((q[20] & 0x1F) << 8) | q[21]
        p.payload = None
        if proto == 6:
            t = 14 + ihl
            if frag != 0 or ip_len < ihl + 20:
                return None                      # fragmento ou TCP truncado: deixa para o scapy
            p.payload = _TCP(*struct.unpack_from("!HHII", q, t))
        elif proto != 1:
            return None
        return p                                  # ICMP: IP sim, TCP não (o scapy usa TCPerror, que não é TCP)

    def __contains__(self, camada):
        nome = camada.__name__
        return nome == "IP" or (nome == "TCP" and self.payload is not None)

    def __getitem__(self, camada):
        nome = camada.__name__
        if nome == "IP":
            return self
        if nome == "TCP" and self.payload is not None:
            return self.payload
        raise IndexError(camada)

    def __len__(self):
        return self._n


_POOL = None


def _pool():
    """Dois processos de trabalho, criados uma vez por simulação (forkserver: sem herdar threads)."""
    global _POOL
    if _POOL is None:
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor
        _POOL = ProcessPoolExecutor(max_workers=2, mp_context=multiprocessing.get_context("forkserver"))
    return _POOL


def varrer_as_duas(edge_capture, client_capture, ips, atacantes, paralelo=True):
    """Varre as duas capturas ao mesmo tempo, em dois processos (resultado idêntico ao sequencial: cada
    varredura é uma função pura do arquivo). Qualquer falha do paralelo → sequencial."""
    if paralelo:
        try:
            pool = _pool()
            fe = pool.submit(varrer, str(edge_capture), ips, list(atacantes), PROTOS_USADOS)
            fc = pool.submit(varrer, str(client_capture), ips, [], PROTOS_USADOS)
            return fe.result(), fc.result()
        except NaoSuportado:
            raise
        except Exception:                      # processo de trabalho indisponível: segue sem paralelo
            pass
    return (varrer(edge_capture, ips, atacantes, PROTOS_USADOS),
            varrer(client_capture, ips, (), PROTOS_USADOS))


def read_kpis_rapido(edge_capture, client_capture, endpoints, duration, atacantes=(), paralelo=True,
                     leve=True, vazio_ok=False):
    """Mesmo resultado de `kpis.read_kpis(...)` + `kpis.count_from(edge, atacantes)`, muito mais rápido.

    Levanta NaoSuportado se alguma captura sair do caso simples (aí use o caminho antigo)."""
    import time as _t
    from scapy.layers.l2 import Ether
    from scapy.layers.inet import IP
    from . import kpis
    t0 = _t.monotonic()
    ips = {ip for ip, _ in endpoints.values()}
    # só TCP/ICMP dos clientes são dissecados: latência, jitter e vazão do SMART filtram `TCP in packet`,
    # então o tráfego UDP (D-ITG) e o flood não mudam nenhum número — só custavam tempo
    (tot_e, menor_e, rel_e, contagem), (tot_c, menor_c, rel_c, _) = varrer_as_duas(
        edge_capture, client_capture, ips, atacantes, paralelo)
    if tot_e + tot_c == 0:
        if not vazio_ok:
            raise ValueError("Captura sem pacotes para medir")
        # janela recortada sem nenhum pacote (p.ex. o resto de uma fase com poucos milissegundos): as
        # métricas do pcap saem com os valores de "sem dado" da calculadora; a latência vem da sonda
        kpis.TEMPOS.clear()
        kpis.TEMPOS.update(leitura_pcap=round(_t.monotonic() - t0, 3), pacotes=0, pacotes_dissecados=0)
        return kpis.calcular(endpoints, {ip: [] for ip, _ in endpoints.values()}, duration), contagem
    origem = min(t for t in (menor_e, menor_c) if t is not None)
    pacotes = []
    for tempo, quadro in rel_e + rel_c:            # mesma ordem do original: borda, depois clientes
        p = Quadro.de_bytes(tempo, quadro) if leve else None
        if p is None:                               # fora do caso simples: o scapy disseca, como antes
            p = Ether(quadro)
            p.time = tempo
        pacotes.append(p)
    pacotes.sort(key=lambda p: p.time)              # estável, como o sorted() do original
    kpis.TEMPOS.clear()
    kpis.TEMPOS.update(leitura_pcap=round(_t.monotonic() - t0, 3), pacotes=tot_e + tot_c,
                       pacotes_dissecados=len(pacotes))
    by_ip = {ip: [] for ip, _ in endpoints.values()}
    for packet in pacotes:
        packet.time = float((packet.time - origem) * 1000)
        if IP in packet:
            for ip in (packet[IP].src, packet[IP].dst):
                if ip in by_ip:
                    by_ip[ip].append(packet)
    return kpis.calcular(endpoints, by_ip, duration), contagem
