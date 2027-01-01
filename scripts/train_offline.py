"""Treina BC ou Decision Transformer offline, dividindo por cenário.

Uso (da raiz do repo, com o venv):
  .venv/bin/python -m scripts.train_offline runs/192.168.0.35 runs/192.168.0.70 \
      --mode dt --epochs 2 --output modelos/dt0

O teste NÃO é usado aqui: só treino e validação. Salva checkpoint, divisão e histórico.
"""

import argparse
import json
import random
from pathlib import Path

import torch

from coord_seg_sla.learning.dataset import build_split, discover, fit_scales, paired, split_by_scenario
from coord_seg_sla.learning.model import ManagementTransformer
from coord_seg_sla.learning.reward import RewardConfig
from coord_seg_sla.learning.train import train


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("roots", nargs="+")
    parser.add_argument("--mode", choices=("bc", "dt"), default="dt")
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--patience", type=int)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--width", type=int, default=48)
    parser.add_argument("--heads", type=int, default=4)
    parser.add_argument("--lam-op", type=float, default=0.15)
    parser.add_argument("--rollback-bonus", type=float, default=None,
                        help="padrão: min(0,05, λ_op·w_act), o máximo que o λ_op permite (0 com λ_op = 0)")
    parser.add_argument("--absolute", action="store_true", help="retorno absoluto em vez de relativo ao A0")
    parser.add_argument("--fractions", type=float, nargs=3, default=(0.70, 0.10, 0.20),
                        metavar=("TREINO", "VAL", "TESTE"))
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument("--split", help="reaproveita um split.json de uma iteração anterior (ex.: configs/split_v3.json)")
    parser.add_argument("--val-de-treino", type=float, default=None, metavar="FRAÇÃO",
                        help="separa esta fração dos cenários de TREINO para a parada antecipada e deixa a "
                             "validação do split intocada (ela fica para o rollout). Ex.: 0.1")
    parser.add_argument("--max-ignorados", type=float, default=0.01,
                        help="aborta se mais que esta fração dos episódios de treino falhar ao carregar")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    if args.rollback_bonus is None:
        args.rollback_bonus = min(0.05, args.lam_op * RewardConfig.w_act)
    config = RewardConfig(lam_op=args.lam_op, rollback_bonus=args.rollback_bonus)
    print(f"recompensa: λ_op={config.lam_op} bônus de rollback={config.rollback_bonus}")
    pairs = paired(discover(args.roots))
    split = (json.loads(Path(args.split).read_text(encoding="utf8")) if args.split
             else split_by_scenario(list(pairs), args.fractions, args.seed))
    if args.val_de_treino:
        # a validação de parada sai do treino; a validação do split não é tocada aqui
        treino = sorted(split["train"])
        random.Random(args.seed).shuffle(treino)
        corte = round(args.val_de_treino * len(treino))
        split = {"train": sorted(treino[corte:]), "val": sorted(treino[:corte]),
                 "origem": f"{args.split}: 'train' dividido {1 - args.val_de_treino:.0%}/{args.val_de_treino:.0%} "
                           f"(semente {args.seed}); 'val' e 'test' do split não usados no treino"}
    data = {}
    for name in ("train", "val"):
        ids = [i for i in split[name] if i in pairs]
        data[name], skipped = build_split(pairs, ids, config, relative=not args.absolute)
        print(f"{name}: {len(ids)} cenários, {len(data[name])} episódios, {len(skipped)} ignorados")
        for folder, reason in skipped[:5]:
            print("  ignorado:", folder, reason)
        if name == "train" and len(skipped) > args.max_ignorados * max(len(data[name]) + len(skipped), 1):
            raise SystemExit(f"PARE: {len(skipped)} episódios de treino não carregaram "
                             f"(máximo {args.max_ignorados:.0%}); veja os motivos acima")

    torch.manual_seed(args.seed)
    model = ManagementTransformer(width=args.width, heads=args.heads)
    fit_scales(model, data["train"])  # as escalas são ajustadas na CPU, antes de mover o modelo
    model.to(args.device)
    print("dispositivo:", args.device)
    history = train(model, data["train"], data["val"], conditioned=args.mode == "dt",
                    epochs=args.epochs, lr=args.lr, batch_size=args.batch_size,
                    patience=args.patience, seed=args.seed)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    torch.save({k: v.cpu() for k, v in model.state_dict().items()}, out / "model.pt")
    (out / "split.json").write_text(json.dumps(split, indent=1), encoding="utf8")
    iniciais = sorted(float(e.returns[0]) for e in data["train"])
    q = lambda p: iniciais[min(len(iniciais) - 1, round(p * (len(iniciais) - 1)))]
    rtg = {"p50": q(0.50), "p75": q(0.75), "p90": q(0.90), "p95": q(0.95), "max": iniciais[-1],
           "n_episodios": len(iniciais), "lam_op": config.lam_op, "rollback_bonus": config.rollback_bonus,
           "descricao": "percentis do retorno total (relativo ao A0) dos episódios de treino: candidatos a RTG"}
    (out / "rtg.json").write_text(json.dumps(rtg, indent=1), encoding="utf8")
    print("RTG candidatos:", {k: round(v, 3) for k, v in rtg.items() if isinstance(v, float)})
    (out / "history.json").write_text(json.dumps({"args": vars(args), "history": history}, indent=1), encoding="utf8")
    print("salvo em", out)


if __name__ == "__main__":
    main()
