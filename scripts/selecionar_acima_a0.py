"""Seleção de trajetórias acima do A0 — etapa de filtragem/empacotamento do ciclo iterativo.

Lê rollouts da política (DT ou BC) feitos nos cenários de TREINO. Cada cenário tem
um A0 (`*-A0-nothing-r*`, o contrafactual sem defesa) e uma ou mais trajetórias da
política (`*-AD-<nome>-r*`). Pareia cada trajetória da política ao A0 da mesma
calibração (mesmo cenário e classes), MANTÉM só as que superam o A0 e as empacota
(junto do A0 pareado) num diretório-incremento que o `train_offline` lê como mais
uma raiz, somando-as ao dataset existente sem descartar nada do que já havia.

É a peça offline do ciclo: a GERAÇÃO (rodar a política nos cenários de treino) depende
de Mininet/ssh e reusa o `rollout_dt.py`; esta etapa não toca no ambiente nem no ataque,
só lê os runs já gravados, pontua e seleciona.

Critério (configurável):
  contencao  (padrão): ρ = containment(política, A0) > limiar. Mede a redução do dano
             de SLA frente a não fazer nada e INDEPENDE de λ_op. Cenários em que o A0
             não sofreu dano (ρ indefinido) são descartados: não há o que conter. É o
             critério alinhado ao objetivo (contenção SLA-aware) e imune ao λ_op provisório.
  retorno   : soma de relative_rewards(política, A0) > limiar, a λ_op fixo (--lam-op,
             padrão 0.0). Use para selecionar pelo retorno que o DT condiciona; 0.0 foca
             no SLA (o custo operacional ainda não está calibrado).

Uso:
    # 1) seleciona e empacota o incremento
    PYTHONPATH="$PWD" python scripts/selecionar_acima_a0.py runs_dt_treino --saida incremento_iter1
    # 2) re-treina somando o incremento ao dataset (mesmo split, comparação justa)
    PYTHONPATH="$PWD" python scripts/train_offline.py ~/dataset_final incremento_iter1 \
        --mode dt --epochs 50 --patience 8 --split dt_iter1/split.json --output dt_iter2
"""
import argparse
import json
import os
import shutil
import statistics
from pathlib import Path

from coord_seg_sla.learning.reward import (RewardConfig, containment, episode_rewards,
                                           load_run, relative_rewards)


def _config(lam_op):
    # o bônus de rollback é limitado a lam_op*w_act; reduz junto para manter o config válido
    return RewardConfig(lam_op=lam_op, rollback_bonus=min(0.05, lam_op * 0.5))


def _cal(meta):
    """Chave de calibração: um A0 só pareia com um AD do mesmo cenário e mesmas classes."""
    return (meta["scenario"]["id"], json.dumps(meta["scenario"].get("classes"), sort_keys=True))


def _nome_politica(meta, folder):
    """Nome da política: do manifesto quando houver, senão do 3º campo do nome da pasta."""
    if meta.get("policy"):
        return meta["policy"]
    partes = folder.name.split("-")
    return partes[2] if len(partes) == 4 else None


def coletar(roots, nome):
    """Agrupa por cenário os A0 e as trajetórias da política `nome`: {cal: {"a0":…, "pol":[…]}}."""
    cenarios = {}
    for root in map(Path, roots):
        for manifest in sorted(root.glob("**/pronto/manifest.json")):
            folder = manifest.parent
            if not (folder / "steps.csv").exists():
                continue
            meta = json.loads(manifest.read_text(encoding="utf8"))
            chave = _cal(meta)
            alvo = cenarios.setdefault(chave, {"a0": None, "pol": [], "meta": meta})
            if meta.get("variant") == "A0":
                alvo["a0"] = alvo["a0"] or folder          # um A0 por calibração basta
            elif meta.get("variant") == "AD" and _nome_politica(meta, folder.parent) == nome:
                alvo["pol"].append(folder)
    return cenarios


def avaliar_par(ad_terms, a0_terms, *, criterio, limiar):
    """Decide se a trajetória AD supera o A0. Devolve (manter, score, rho, retorno)."""
    rho = containment(ad_terms, a0_terms)
    retorno = sum(relative_rewards(ad_terms, a0_terms))
    if criterio == "contencao":
        manter = rho is not None and rho > limiar
        score = rho
    else:  # retorno
        manter = retorno > limiar
        score = retorno
    return manter, score, rho, retorno


def _publicar(destino, origem_pronto, copiar):
    """Expõe a pasta `pronto/` de um run no incremento (symlink por padrão, cópia se pedido)."""
    run = origem_pronto.parent.name                      # <id>-<variante>-<nome>-r<rep>
    alvo = destino / run / "pronto"
    if alvo.exists() or alvo.is_symlink():
        if alvo.is_symlink() or not alvo.is_dir():
            alvo.unlink()
        else:
            shutil.rmtree(alvo)
    alvo.parent.mkdir(parents=True, exist_ok=True)
    if copiar:
        shutil.copytree(origem_pronto, alvo)
    else:
        os.symlink(origem_pronto.resolve(), alvo)
    return run


def selecionar(roots, saida, *, nome="dt", criterio="contencao", limiar=0.0, lam_op=0.0,
               copiar=False, log=print):
    """Seleciona as trajetórias acima do A0 e empacota o incremento. Devolve o resumo."""
    config = _config(lam_op)
    cenarios = coletar(roots, nome)
    saida = Path(saida)
    saida.mkdir(parents=True, exist_ok=True)

    mantidas, descartadas, ignoradas = [], [], []
    a0_publicados = set()
    for chave, info in sorted(cenarios.items()):
        sid = chave[0]
        if info["a0"] is None or not info["pol"]:
            if info["pol"]:
                ignoradas.append((sid, "sem A0 no conjunto"))
            continue
        _, a0_rows = load_run(info["a0"])
        a0_terms = episode_rewards(info["meta"]["scenario"], a0_rows, config)
        for ad in sorted(info["pol"]):
            try:
                ad_meta, ad_rows = load_run(ad)
                ad_terms = episode_rewards(ad_meta["scenario"], ad_rows, config)
                manter, score, rho, retorno = avaliar_par(
                    ad_terms, a0_terms, criterio=criterio, limiar=limiar)
            except (ValueError, KeyError) as erro:
                ignoradas.append((ad.parent.name, str(erro)))
                continue
            registro = dict(cenario=sid, run=ad.parent.name, rho=rho, retorno=retorno, score=score)
            if manter:
                _publicar(saida, ad, copiar)
                if sid not in a0_publicados:                # o A0 pareado vai junto (auto-contido)
                    _publicar(saida, info["a0"], copiar)
                    a0_publicados.add(sid)
                mantidas.append(registro)
            else:
                descartadas.append(registro)

    resumo = dict(criterio=criterio, limiar=limiar, lam_op=lam_op, nome=nome,
                  avaliadas=len(mantidas) + len(descartadas), mantidas=len(mantidas),
                  descartadas=len(descartadas), ignoradas=len(ignoradas),
                  cenarios_mantidos=len(a0_publicados),
                  detalhe=dict(mantidas=mantidas, descartadas=descartadas, ignoradas=ignoradas))
    (saida / "selecao.json").write_text(json.dumps(resumo, indent=1), encoding="utf8")

    def _media(regs, campo):
        vals = [r[campo] for r in regs if r[campo] is not None]
        return statistics.mean(vals) if vals else float("nan")

    log(f"política={nome}  critério={criterio}  limiar={limiar}  λ_op={lam_op}")
    log(f"avaliadas={resumo['avaliadas']}  mantidas={resumo['mantidas']}  "
        f"descartadas={resumo['descartadas']}  ignoradas={resumo['ignoradas']}")
    if mantidas:
        log(f"  mantidas:   ρ médio={_media(mantidas,'rho'):+.4f}  retorno médio={_media(mantidas,'retorno'):+.4f}")
    if descartadas:
        log(f"  descartadas: ρ médio={_media(descartadas,'rho'):+.4f}  retorno médio={_media(descartadas,'retorno'):+.4f}")
    log(f"incremento em {saida}  ({resumo['cenarios_mantidos']} cenários com A0 pareado)")
    return resumo


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("roots", nargs="+", help="raízes com os rollouts da política nos cenários de treino")
    ap.add_argument("--saida", required=True, help="diretório-incremento a gravar")
    ap.add_argument("--nome", default="dt", help="nome da política a filtrar (dt, bc, ...)")
    ap.add_argument("--criterio", choices=("contencao", "retorno"), default="contencao")
    ap.add_argument("--limiar", type=float, default=0.0, help="mantém só score > limiar (padrão 0)")
    ap.add_argument("--lam-op", type=float, default=0.0, help="λ_op do critério de retorno (padrão 0.0)")
    ap.add_argument("--copiar", action="store_true", help="copia as pastas em vez de criar symlink")
    args = ap.parse_args()
    selecionar(args.roots, args.saida, nome=args.nome, criterio=args.criterio,
               limiar=args.limiar, lam_op=args.lam_op, copiar=args.copiar)


if __name__ == "__main__":
    main()
