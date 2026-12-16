import json
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Alert:
    src_addr: str
    dst_addr: str
    rule: str
    timestamp: str


def run_snort_on_pcap(pcap_path, cfg, raw_path=None):
    folder = Path(__file__).parent
    args = [
        "snort",
        "-q",
        "-k",
        "none",  # ignora checksum: captura local no veth tem offload (checksum vazio)
        "-c",
        str(cfg),
        "-r",
        str(pcap_path),
        "-R",
        str(folder / "rules/ddos.rules"),
        "-A",
        "alert_json",
        "--lua",
        (folder / "snort.lua").read_text(),
    ]
    output = subprocess.run(args, check=True, stdout=subprocess.PIPE).stdout
    if raw_path:
        Path(raw_path).write_bytes(output)
    return [Alert(**json.loads(line)) for line in output.splitlines() if line.strip()]


def alerts_to_host_flags(alerts, ip_to_host):
    """Marca o host quando qualquer IP associado a ele aparece como origem."""
    flags = dict.fromkeys(ip_to_host.values(), 0)
    for alert in alerts:
        if alert.src_addr in ip_to_host:
            flags[ip_to_host[alert.src_addr]] = 1
    return flags
