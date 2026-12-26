"""Seleção das melhores repetições por cenário — descarta a(s) pior(es) trajetória(s) AD.

Monta um dataset de treino mais limpo sem coletar nada novo: para cada cenário, pareia
todas as repetições AD ao A0 da mesma calibração, ranqueia as reps pelo **retorno relativo
ao A0** e **descarta as D piores** (padrão D=1 = tira a pior da trinca), mantendo as demais
(sempre ao menos 1). Empacota as reps mantidas (+ o A0 pareado) numa raiz-incremento que o
`train_offline` lê — mesma mecânica do `selecionar_acima_a0`.

Por que ranquear a λ_op=0 (padrão): dentro de um cenário o A0 é fixo, então o retorno
relativo a λ_op=0 mede só o desfecho de SLA (quanto a defesa conteve o dano). Assim a "pior"
é a que defendeu pior — e não a que simplesmente agiu mais (o custo operacional provisório
não decide o que descartar). Passe --lam-op 0.15 se quiser ranquear pela recompensa de treino.

Não inclui o 00 e nunca transforma o A0 em episódio: o A0 entra só para o loader parear.

Uso:
    PYTHONPATH="$PWD" python scripts/selecionar_melhores_reps.py runs_v2 --saida treino_best2
    # treina na raiz filtrada (best-2-de-3). Split novo sobre todos os cenários:
    PYTHONPATH="$PWD" python scripts/train_offline.py treino_best2 --mode dt --epochs 50 \
        --patience 8 --output dt_best2
    # ...ou reusando o split antigo, para comparar com o modelo anterior:
    #   --split dt_iter1/split.json
"""
import argparse
import json
import statistics
from pathlib import Path

from coord_seg_sla.learning.reward import episode_rewards, load_run, relative_rewards
from scripts.selecionar_acima_a0 import _cal, _config, _publicar


def coletar(roots, nome=None):
    """Agrupa por calibração: {cal: {"a0": pasta, "ad": [pastas], "meta": meta}}.

    `nome` restringe as reps AD a uma política (ex.: só as da mixture); None pega todas.
    """
    cenarios = {}
    for root in map(Path, roots):
        for manifest in sorted(root.glob("**/pronto/manifest.json")):
            folder = manifest.parent
            if not (folder / "steps.csv").exists():
                continue
            meta = json.loads(manifest.read_text(encoding="utf8"))
            alvo = cenarios.setdefault(_cal(meta), {"a0": None, "ad": [], "meta": meta})
            if meta.get("variant") == "A0":
                alvo["a0"] = alvo["a0"] or folder
            elif meta.get("variant") == "AD" and (nome is None or meta.get("policy") == nome):
                alvo["ad"].append(folder)
    return cenarios


def ranquear(ad_folders, a0_terms, scenario, config):
    """Ordena as reps da MELHOR para a pior pelo retorno relativo ao A0. Ignora as que falham."""
    pontuadas = []
    for ad in sorted(ad_folders):
        try:
            _, rows = load_run(ad)
            ret = sum(relative_rewards(episode_rewards(scenario, rows, config), a0_terms))
        except (ValueError, KeyError):
            continue
        pontuadas.append((ret, ad))
    pontuadas.sort(key=lambda par: par[0], reverse=True)
    return pontuadas


def selecionar(roots, saida, *, descartar=1, lam_op=0.0, nome=None, copiar=False, log=print):
    """Descarta as `descartar` piores reps por cenário e empacota o restante. Devolve o resumo."""
    config = _config(lam_op)
    cenarios = coletar(roots, nome)
    saida = Path(saida)
    saida.mkdir(parents=True, exist_ok=True)

    mantidas, descartadas, ignorados = [], [], []
    cenarios_ok = 0
    for cal, info in sorted(cenarios.items()):
        sid = cal[0]
        if info["a0"] is None or not info["ad"]:
            if info["ad"]:
                ignorados.append((sid, "sem A0 no conjunto"))
            continue
        _, a0_rows = load_run(info["a0"])
        a0_terms = episode_rewards(info["meta"]["scenario"], a0_rows, config)
        ranque = ranquear(info["ad"], a0_terms, info["meta"]["scenario"], config)
        if not ranque:
            ignorados.append((sid, "nenhuma rep AD carregável"))
            continue
        corte = max(1, len(ranque) - descartar)          # mantém ao menos 1
        publicou_a0 = False
        for pos, (ret, ad) in enumerate(ranque):
            registro = dict(cenario=sid, run=ad.parent.name, retorno=ret, posicao=pos)
            if pos < corte:
                _publicar(saida, ad, copiar)
                if not publicou_a0:
                    _publicar(saida, info["a0"], copiar)
                    publicou_a0 = True
                mantidas.append(registro)
            else:
                descartadas.append(registro)
        cenarios_ok += 1

    resumo = dict(descartar=descartar, lam_op=lam_op, nome=nome, cenarios=cenarios_ok,
                  mantidas=len(mantidas), descartadas=len(descartadas), ignorados=len(ignorados),
                  detalhe=dict(mantidas=mantidas, descartadas=descartadas, ignorados=ignorados))
    (saida / "selecao.json").write_text(json.dumps(resumo, indent=1), encoding="utf8")

    def _media(regs):
        vals = [r["retorno"] for r in regs]
        return statistics.mean(vals) if vals else float("nan")

    log(f"descartar={descartar} pior(es)/cenário  λ_op={lam_op}  política={nome or 'todas'}")
    log(f"cenários={cenarios_ok}  reps mantidas={len(mantidas)}  descartadas={len(descartadas)}  "
        f"ignorados={len(ignorados)}")
    if mantidas:
        log(f"  retorno médio — mantidas={_media(mantidas):+.4f}  descartadas={_media(descartadas):+.4f}")
    log(f"raiz de treino em {saida}")
    return resumo


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("roots", nargs="+", help="raízes com os runs coletados (runs_v2, dataset_final, ...)")
    ap.add_argument("--saida", required=True, help="raiz de treino filtrada a gravar")
    ap.add_argument("--descartar", type=int, default=1, help="quantas das piores reps tirar por cenário (padrão 1)")
    ap.add_argument("--lam-op", type=float, default=0.0, help="λ_op do ranqueamento (padrão 0.0 = foco no SLA)")
    ap.add_argument("--nome", default=None, help="restringe a uma política AD (ex.: mixture); padrão: todas")
    ap.add_argument("--copiar", action="store_true", help="copia as pastas em vez de criar symlink")
    args = ap.parse_args()
    if args.descartar < 0:
        ap.error("--descartar deve ser >= 0")
    selecionar(args.roots, args.saida, descartar=args.descartar, lam_op=args.lam_op,
               nome=args.nome, copiar=args.copiar)


if __name__ == "__main__":
    main()
