import argparse
from pathlib import Path
from coord_seg_sla.experiments.recorded import import_episode


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("description", type=Path)
    p.add_argument("--cfg", required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    import_episode(args.description, args.cfg, args.output)
