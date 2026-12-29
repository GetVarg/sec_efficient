"""Divide entre as máquinas o que falta do ciclo (rollout do DT nos cenários de treino).

O `rollout_dt.py` retoma sozinho o que já terminou, mas só enxerga o disco da PRÓPRIA
máquina. Para pôr uma máquina nova no ciclo (ex.: a pc4) sem duplicar cenário, este script
lê a listagem do que cada máquina já tem e gera um arquivo de ids por máquina:

  * cenário COMPLETO (já tem as R reps AD em alguma máquina) → fica de fora;
  * cenário COMEÇADO numa máquina (tem 00, A0 ou parte das reps) → volta para a MESMA
    máquina: refazer em outra recalibraria o SLA (00 novo) e misturaria calibrações;
  * cenário NÃO COMEÇADO → distribuído por peso (máquina mais rápida pega mais), alternando
    para que cada uma receba uma mistura de cenários grandes e pequenos.

Cada arquivo sai no formato do `--test-ids` (`{"test_ids": [...]}`); na máquina, roda-se o
`rollout_dt.py` com `--num-workers-global 1 --worker-global-id 0` e o arquivo dela.

Listagem de uma máquina (uma linha por run concluída; caminho até `pronto` ou só o nome):
    ls -d runs_dt_cycle/w*/*/pronto > feitos_book.txt

Uso:
    python scripts/dividir_ciclo.py --ids train_ids_cycle.json \
        --feitos book=feitos_book.txt mint35=feitos_mint35.txt \
        --pesos book=2 pc4=2 mint35=1 --reps 4 --saida ciclo_ids
"""
import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

RUN = re.compile(r"^(?P<sid>[^-/]+)-(?P<variant>00|A0|AD)-(?P<name>[^/]+)-r(?P<rep>\d+)$")


def ler_ids(path):
    """Aceita o formato do --test-ids ({"test_ids": [...]}) ou um split.json ({"train": [...]})."""
    data = json.loads(Path(path).read_text())
    if isinstance(data, list):
        return list(data)
    for chave in ("test_ids", "train"):
        if chave in data:
            return list(data[chave])
    raise ValueError(f"{path}: esperado 'test_ids' ou 'train'")


def ler_feitos(linhas):
    """{sid: {"ad": {reps}, "outros": n}} a partir das linhas da listagem."""
    feitos = defaultdict(lambda: {"ad": set(), "outros": 0})
    for linha in linhas:
        partes = [p for p in linha.strip().split("/") if p]
        if partes and partes[-1] == "pronto":
            partes = partes[:-1]
        if not partes:
            continue
        m = RUN.match(partes[-1])
        if not m:
            continue
        if m["variant"] == "AD":
            feitos[m["sid"]]["ad"].add(int(m["rep"]))
        else:
            feitos[m["sid"]]["outros"] += 1
    return feitos


def ordem_ponderada(pesos):
    """Sequência que alterna as máquinas na proporção dos pesos: {a:2,b:2,c:1} → a b a b c."""
    restantes = dict(pesos)
    seq = []
    while any(restantes.values()):
        for nome in pesos:
            if restantes[nome] > 0:
                seq.append(nome)
                restantes[nome] -= 1
    return seq


def dividir(ids, feitos_por_maquina, pesos, reps):
    """Devolve ({maquina: [ids]}, resumo)."""
    completos = set()
    for feitos in feitos_por_maquina.values():
        for sid, info in feitos.items():
            if len(info["ad"]) >= reps:
                completos.add(sid)

    atribuicao = {nome: [] for nome in pesos}
    for nome in feitos_por_maquina:
        atribuicao.setdefault(nome, [])
    seq = ordem_ponderada(pesos)
    resumo = {"total": len(ids), "completos": 0, "retomar": 0, "novos": 0}
    k = 0
    for sid in ids:
        if sid in completos:
            resumo["completos"] += 1
            continue
        donos = [nome for nome, feitos in feitos_por_maquina.items() if sid in feitos]
        if donos:
            # começado: volta para quem tem o 00/A0 (a de mais reps, se houver mais de uma)
            dono = max(donos, key=lambda n: (len(feitos_por_maquina[n][sid]["ad"]),
                                             feitos_por_maquina[n][sid]["outros"]))
            atribuicao[dono].append(sid)
            resumo["retomar"] += 1
            continue
        atribuicao[seq[k % len(seq)]].append(sid)
        k += 1
        resumo["novos"] += 1
    return atribuicao, resumo


def _pares(itens, conv):
    out = {}
    for item in itens:
        nome, _, valor = item.partition("=")
        if not nome or not valor:
            raise SystemExit(f"esperado nome=valor, veio {item!r}")
        out[nome] = conv(valor)
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--ids", required=True, help="ids do ciclo (o mesmo --test-ids usado) ou split.json")
    p.add_argument("--feitos", nargs="*", default=[], help="maquina=listagem.txt (o que ela já tem)")
    p.add_argument("--pesos", nargs="+", required=True, help="maquina=peso (quem recebe cenário novo)")
    p.add_argument("--reps", type=int, default=4, help="reps AD que contam como cenário completo")
    p.add_argument("--saida", type=Path, default=Path("ciclo_ids"))
    args = p.parse_args()

    pesos = _pares(args.pesos, int)
    if any(v < 0 for v in pesos.values()) or not any(pesos.values()):
        p.error("pesos devem ser >= 0 e ao menos um > 0")
    arquivos = _pares(args.feitos, Path)
    feitos = {nome: ler_feitos(path.read_text().splitlines()) for nome, path in arquivos.items()}
    ids = ler_ids(args.ids)

    atribuicao, resumo = dividir(ids, feitos, pesos, args.reps)
    args.saida.mkdir(parents=True, exist_ok=True)
    print(f"ciclo: {resumo['total']} cenários | completos {resumo['completos']} | "
          f"retomar {resumo['retomar']} | novos {resumo['novos']}")
    for nome, lista in atribuicao.items():
        destino = args.saida / f"ids_{nome}.json"
        destino.write_text(json.dumps({"test_ids": lista}, indent=1))
        print(f"  {nome}: {len(lista)} cenários → {destino}")


if __name__ == "__main__":
    main()
