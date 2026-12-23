"""Robustez: dá 30s (era 5s) para o servidor de backend subir sob carga.

Corrige o `RuntimeError: Servidor indisponível` que aparece quando a máquina está
ocupada (várias instâncias Mininet + flood) e o servidor demora >5s para imprimir
'pronto'. Base-independente; aborta sem corromper se não casar. Raiz do repo:
    python aplicar_timeout_servidor.py
Depois:
    PYTHONPATH=. python -m pytest -m "not vm" -q
    git add -A && git commit -m "robustez: 30s para o servidor de backend subir (evita 'Servidor indisponivel' sob carga)"
"""
from pathlib import Path

EDITS = [
 ("coord_seg_sla/net/defenses_remtd.py",
  '''                    not select.select([proc.stdout], [], [], 5)[0]''',
  '''                    not select.select([proc.stdout], [], [], 30)[0]'''),
]


def main():
    for path, old, new in EDITS:
        p = Path(path)
        text = p.read_text(encoding="utf8")
        n = text.count(old)
        if n != 1:
            raise SystemExit(f"ABORTADO: trecho {'não encontrado' if n == 0 else f'ambíguo ({n}x)'} em {path}")
        p.write_text(text.replace(old, new), encoding="utf8")
        print("  editado", path)
    print("OK — teste e comite.")


if __name__ == "__main__":
    main()
