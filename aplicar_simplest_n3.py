"""Coleta mais leve: teto de 3 atacantes + fila pega a METADE MAIS SIMPLES.

Base-independente: substituição exata; aborta sem corromper se um trecho não casar.
Raiz do repo:
    python aplicar_simplest_n3.py
Depois:
    PYTHONPATH=. python -m pytest -m "not vm" -q
    git add -A && git commit -m "coleta leve: teto de 3 atacantes e selecao dos cenarios mais simples na fila"
"""
from pathlib import Path

EDITS = [
 # 1) teto de 3 atacantes (era 1..5)
 ("coord_seg_sla/experiments/topologies_v2.py",
  '''        n_attackers = rng.randint(1, 5)''',
  '''        n_attackers = rng.randint(1, 3)'''),

 # 2) flag --simplest na fila
 ("scripts/queue_v2.py",
  '''    parser.add_argument("--prefer", choices=("large", "small"), default="large",
                        help="large: maior job que cabe; small: menor que cabe (máquinas de pouca RAM)")
    args = parser.parse_args(argv)''',
  '''    parser.add_argument("--prefer", choices=("large", "small"), default="large",
                        help="large: maior job que cabe; small: menor que cabe (máquinas de pouca RAM)")
    parser.add_argument("--simplest", action="store_true",
                        help="com --first N, pega os N cenários de MENOR topologia (metade mais simples)")
    args = parser.parse_args(argv)'''),

 # 3) init da fila: seleciona os N menores (preservando o índice original p/ o sharding)
 ("scripts/queue_v2.py",
  '''            from coord_seg_sla.experiments.scenarios import bank
            scenarios = list(bank(args.scenarios))[: args.first]
            ready = completed_ids(args.roots)
            costs = {i: s.get("ram_hosts", len(s["topology"])) for i, s in enumerate(scenarios)}
            done = {i for i, s in enumerate(scenarios) if s["id"] in ready}''',
  '''            from coord_seg_sla.experiments.scenarios import bank
            todos = list(bank(args.scenarios))
            custo = lambda s: s.get("ram_hosts", len(s["topology"]))
            if args.simplest:   # os N de MENOR topologia, preservando o índice original (sharding)
                indices = sorted(range(len(todos)), key=lambda i: custo(todos[i]))[: args.first]
            else:
                indices = list(range(len(todos)))[: args.first]
            ready = completed_ids(args.roots)
            costs = {i: custo(todos[i]) for i in sorted(indices)}
            done = {i for i in costs if todos[i]["id"] in ready}'''),
]


def main():
    for path, old, new in EDITS:
        p = Path(path)
        text = p.read_text(encoding="utf8")
        n = text.count(old)
        if n != 1:
            raise SystemExit(f"ABORTADO: trecho {'não encontrado' if n == 0 else f'ambíguo ({n}x)'} em {path}\n"
                             f"(me avise que eu mando o trecho à mão)")
        p.write_text(text.replace(old, new), encoding="utf8")
        print("  editado", path)
    print("OK — rode os testes e comite.")


if __name__ == "__main__":
    main()
