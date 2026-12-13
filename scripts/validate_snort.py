import argparse
from collections import Counter
from coord_seg_sla.detection.snort import run_snort_on_pcap


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("pcap")
    parser.add_argument("--cfg", required=True)
    args = parser.parse_args()
    print(dict(Counter(a.src_addr for a in run_snort_on_pcap(args.pcap, args.cfg))))


if __name__ == "__main__":
    main()
