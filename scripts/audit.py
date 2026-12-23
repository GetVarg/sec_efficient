"""Auditoria determinística e estatística do dataset gerado.

Complementa o quality_report (resumo) e o inspect_run (um caso) com três olhares
pensados para *desconfiar* dos dados — a preocupação de "bom demais":

  [1] Invariantes por run (determinístico): forma do registro, limites físicos
      das métricas (pega latência-lixo), higiene de rótulo (variante sem ataque
      não pode ter atacante), coerência action_class<->action_type e, o mais
      forte, RECOMPUTAÇÃO da recompensa a partir dos samples gravados — se o
      valor registrado não bate com o recalculado, algo foi adulterado.

  [2] Detecção: separa verdadeiro-positivo (passo com ataque ativo) de
      falso-positivo (passo sem ataque), por tipo. A taxa de falso-positivo é o
      quanto o Snort dispara sozinho (ex.: a regra GET na própria sonda).

  [3] Distribuições por fase/variante (percentis, não médias) e o "tamanho da
      mordida" (deslocamento da latência durante-antes) por tipo de ataque.

  [4] Amostra estratificada: um run por (tipo x variante), para alimentar o
      inspect_run e não revisar sempre o mesmo caso fácil.

Uso:
  python -m scripts.audit runs [runs/<outra> ...] [--output auditoria]
  python -m scripts.audit runs --amostra        # só a matriz tipo x variante
"""

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

from coord_seg_sla.core.reward import SmartReward

csv.field_size_limit(10 ** 9)  # as linhas trazem o JSON ddos samples, são enormes

COLAPSO_S = 2.5     # o reward trata >=2.5s como colapso (terminal) -- é dado válido
LIXO_S = 60.0       # latência fisicamente impossível nesta emulação -> medição-lixo
IDLE = {"NOTHING", "NO_ACTION"}
EPS = 1e-6


def iter_runs(roots):
    """Gera (pronto, meta, linhas) por run concluído, em ordem de passo."""
    for root in roots:
        for pronto in sorted(Path(root).glob("w*/*/pronto")):
            steps = pronto / "steps.csv"
            if not steps.exists():
                continue
            manifest = pronto / "manifest.json"
            meta = json.loads(manifest.read_text()) if manifest.exists() else {}
            with steps.open(encoding="utf8") as stream:
                rows = list(csv.DictReader(stream))
            rows.sort(key=lambda r: int(r["step"]))
            yield pronto, meta, rows


def host_group_indices(obs):
    return [i for i, e in enumerate(obs["entity_type"]) if e == "HOST_GROUP"]


def detected(obs):
    return any(obs["attack_detected"][i] for i in host_group_indices(obs))


def violation(obs):
    worst = 0.0
    hit = False
    for i in host_group_indices(obs):
        margin = min(obs["sla"][i][1:])
        if margin < 0:
            hit = True
            worst = max(worst, -margin)
    return hit, worst


def mean_latency(obs):
    """Latência média (s) entre grupos de hosts no passo, do KPI gravado."""
    idx = host_group_indices(obs)
    return statistics.mean(obs["kpi"][i][2] for i in idx) if idx else 0.0


def active(truth):
    """O passo estava de fato sob ataque, segundo o ground_truth (oráculo)."""
    return bool(truth.get("source_groups")) or bool(truth.get("attackers"))


# ---------------------------------------------------------------- invariantes
def check_shape(obs):
    n = len(obs["entity_type"])
    return all(len(obs[k]) == n for k in ("kpi", "sla", "attack_detected", "mask"))


def check_bounds(obs):
    """Métricas sem lixo/sentinela: finitas, não-negativas, abaixo do teto físico.

    Latência alta (até colapso) é dado válido; só valores impossíveis (>LIXO_S,
    o sentinela 30.0, NaN/inf, negativos, perda fora de [0,1]) reprovam.
    """
    for i in host_group_indices(obs):
        lat_max, lat_mean = obs["kpi"][i][1], obs["kpi"][i][2]
        jit_mean = obs["kpi"][i][6]
        loss = obs["kpi"][i][-1]
        for v in (lat_max, lat_mean, jit_mean):
            if not math.isfinite(v) or v < 0 or v > LIXO_S:
                return False, v
        if not math.isfinite(loss) or not (0.0 <= loss <= 1.0):
            return False, loss
    return True, None


def is_collapse(obs):
    """Passo com colapso de latência (>=2.5s) -- dado válido, só contabilizado."""
    return any(obs["kpi"][i][2] >= COLAPSO_S for i in host_group_indices(obs))


def check_class(action, action_class):
    """Coerência barata: o que é inequívoco na taxonomia tem que bater."""
    name = action.get("action_type")
    if name in IDLE:
        return action_class == "nada"
    if name == "bw_increase":
        return action_class == "relaxamento"
    if name == "port_hopping":
        return action_class == "contencao"
    return action_class in {"contencao", "adaptacao", "relaxamento"}


def recompute_rewards(rows):
    """Replica o SmartReward sobre os samples gravados e compara com o registrado.

    Não conhecemos o custo de recurso (bandwidth_added) de cada passo, mas ele só
    SUBTRAI: então registrado <= recomputado sempre; e vale igualdade nos passos
    IDLE (custo zero) e nos terminais (custo não aplicado). Viola isso => adulterado.
    """
    reward = SmartReward()
    piores = []
    for row in rows:
        truth = json.loads(row["ground_truth"])
        res = json.loads(row["resources"])
        action = json.loads(row["action"])
        legit = list(truth["legitimate"].values())
        idle = action.get("action_type") in IDLE
        # o step() real passa effective=True fixo (smart_env.py); o campo gravado
        # em resources["effective"] é outra coisa e não entra no reward.
        recomputado = reward.evaluate(legit, idle, True)
        registrado = float(row["reward"])
        # terminal se alguma métrica média estourou os limites do reward
        medias = [statistics.mean(h[k] for h in legit) for k in ("latency_s", "jitter_s")]
        terminal = any(m >= 2.5 or m <= 0.0002 for m in medias)
        exato = idle or terminal
        delta = registrado - recomputado
        if (exato and abs(delta) > 1e-4) or (not exato and delta > 1e-4):
            piores.append({"step": row["step"], "registrado": round(registrado, 4),
                           "recomputado": round(recomputado, 4), "exato": exato})
    return piores


# -------------------------------------------------------------------- auditar
def auditar(roots):
    inv = defaultdict(lambda: {"ok": 0, "total": 0})
    falhas = []
    detec = defaultdict(lambda: {"tp": 0, "fn": 0})
    fp = {"fp": 0, "tn": 0}
    fase_lat = defaultdict(list)          # (variante, fase) -> [latências]
    mordida = defaultdict(lambda: {"antes": [], "durante": []})  # tipo -> latências
    contingencia = defaultdict(lambda: defaultdict(int))  # tipo -> (det,viol) -> n
    sla_tv = defaultdict(lambda: {"passos": 0, "violou": 0, "excessos": []})  # (tipo,variante)
    timeline = {}                         # id do cenário -> série de excesso por passo, por variante
    colapso = defaultdict(int)            # variante -> passos com latência >=2.5s
    reacao = defaultdict(list)            # variante -> passos do início do ataque à 1a contenção (None=não contido)
    dur_viol = defaultdict(list)          # variante -> maior sequência de passos violados sob ataque
    recuperou = defaultdict(lambda: {"sim": 0, "nao": 0})  # variante -> SLA limpa na fase depois
    amostra = {}                          # (tipo, variante) -> caminho do run
    n_runs = n_steps = 0

    for pronto, meta, rows in iter_runs(roots):
        n_runs += 1
        variante = rows[0]["variant"] if rows else "?"
        # o tipo do run vem do manifesto (o passo "antes" não tem attack_type);
        # fallback: qualquer passo ativo.
        tipo_run = (meta.get("scenario", {}).get("attack", {}) or {}).get("type")
        if not tipo_run:
            for r in rows:
                t = json.loads(r["ground_truth"]).get("attack_type")
                if t:
                    tipo_run = t
                    break
        tipo_run = tipo_run or "sem_ataque"
        amostra.setdefault((tipo_run, variante), str(pronto.parent))

        fases_run, viol_run, classes_run, exc_run = [], [], [], []  # séries do run

        # passos contíguos 0..N-1
        inv["passos_contiguos"]["total"] += 1
        inv["passos_contiguos"]["ok"] += int(
            [int(r["step"]) for r in rows] == list(range(len(rows))))

        # recompute do reward (run inteiro, estado em ordem)
        if rows and "reward" in rows[0]:
            inv["reward_recomputavel"]["total"] += 1
            piores = recompute_rewards(rows)
            inv["reward_recomputavel"]["ok"] += int(not piores)
            if piores:
                falhas.append({"run": meta.get("run", str(pronto)), "reward": piores[:3]})

        for row in rows:
            n_steps += 1
            obs = json.loads(row["observation"])
            truth = json.loads(row["ground_truth"])
            res = json.loads(row["resources"])
            action = json.loads(row["action"])
            fase = res.get("phase", "?")

            for nome, ok in (("forma", check_shape(obs)),
                             ("classe_acao", check_class(action, row.get("action_class")))):
                inv[nome]["total"] += 1
                inv[nome]["ok"] += int(ok)
                if not ok:
                    falhas.append({"run": meta.get("run"), "step": row["step"], "check": nome})

            ok_lim, ruim = check_bounds(obs)
            inv["limite_fisico"]["total"] += 1
            inv["limite_fisico"]["ok"] += int(ok_lim)
            if not ok_lim:
                falhas.append({"run": meta.get("run"), "step": row["step"],
                               "check": "limite_fisico", "valor": ruim})

            # higiene de rótulo: variante sem ataque não pode ter atacante
            sem_ataque = variante in ("00")
            inv["higiene_rotulo"]["total"] += 1
            inv["higiene_rotulo"]["ok"] += int(not (sem_ataque and active(truth)))
            if sem_ataque and active(truth):
                falhas.append({"run": meta.get("run"), "step": row["step"],
                               "check": "higiene_rotulo", "variante": variante})

            # detecção: TP/FN quando ativo, FP/TN quando não
            det = detected(obs)
            if active(truth):
                tipo = truth.get("attack_type") or "?"
                detec[tipo]["tp" if det else "fn"] += 1
            else:
                fp["fp" if det else "tn"] += 1

            # distribuições, colapso e mordida
            lat = mean_latency(obs)
            hit, worst = violation(obs)
            # SLA por tipo (nominal do cenário) x variante -- inclui 00/0D como base
            b = sla_tv[(tipo_run, variante)]
            b["passos"] += 1
            b["violou"] += int(hit)
            if hit:
                b["excessos"].append(worst)
            fase_lat[(variante, fase)].append(lat)
            fases_run.append(fase)
            viol_run.append(hit)
            exc_run.append(round(worst, 4))
            classes_run.append(row.get("action_class"))
            if is_collapse(obs):
                colapso[variante] += 1
            if active(truth):
                tipo = truth.get("attack_type") or "?"
                contingencia[tipo][(det, hit)] += 1
            if variante in ("A0", "AD"):
                tipo = tipo_run
                if fase == "antes":
                    mordida[tipo]["antes"].append(lat)
                elif fase == "durante":
                    mordida[tipo]["durante"].append(lat)

        # --- reação e contenção (por run) -------------------------------
        durante = [i for i, f in enumerate(fases_run) if f == "durante"]
        if durante:
            inicio = durante[0]
            # passos do início do ataque até a 1a ação de contenção
            cont = next((i for i in range(inicio, len(classes_run))
                         if classes_run[i] == "contencao"), None)
            reacao[variante].append(None if cont is None else cont - inicio)
            # maior sequência de passos violados sob ataque
            seq = maior = 0
            for i in durante:
                seq = seq + 1 if viol_run[i] else 0
                maior = max(maior, seq)
            dur_viol[variante].append(maior)
        # recuperação: SLA limpa em todos os passos "depois"
        depois = [i for i, f in enumerate(fases_run) if f == "depois"]
        if depois and durante:
            recuperou[variante]["sim" if not any(viol_run[i] for i in depois) else "nao"] += 1

        # linha do tempo: excesso de SLA por passo, agrupando as 4 variantes do cenário
        sid = rows[0]["episode"] if rows else ""
        tl = timeline.setdefault(sid, {"tipo": tipo_run, "fases": fases_run, "variantes": {}})
        tl["fases"] = fases_run
        tl["variantes"].setdefault(variante, exc_run)

    return {
        "n_runs": n_runs, "n_steps": n_steps,
        "invariantes": {k: dict(v) for k, v in inv.items()},
        "falhas": falhas,
        "deteccao": {k: dict(v) for k, v in detec.items()},
        "falso_positivo": fp,
        "fase_lat": {f"{v}/{f}": vals for (v, f), vals in fase_lat.items()},
        "mordida": {k: dict(v) for k, v in mordida.items()},
        "colapso": dict(colapso),
        "reacao": {k: v for k, v in reacao.items()},
        "dur_violacao": {k: v for k, v in dur_viol.items()},
        "recuperacao": {k: dict(v) for k, v in recuperou.items()},
        "contingencia": {k: {f"{d}|{h}": n for (d, h), n in v.items()}
                         for k, v in contingencia.items()},
        "sla_tipo_variante": _nest_sla(sla_tv),
        "linha_do_tempo": timeline,
        "amostra": {f"{t}/{var}": p for (t, var), p in sorted(amostra.items())},
    }


def _nest_sla(sla_tv):
    """{(tipo,variante): bucket} -> {tipo: {variante: {taxa_violacao, excesso_medio, passos}}}."""
    out = defaultdict(dict)
    for (tipo, var), b in sla_tv.items():
        passos = b["passos"] or 1
        out[tipo][var] = {
            "passos": b["passos"],
            "taxa_violacao": round(b["violou"] / passos, 3),
            "excesso_medio": round(statistics.mean(b["excessos"]), 4) if b["excessos"] else 0.0,
        }
    return {k: v for k, v in sorted(out.items())}


def pct(vals, p):
    if not vals:
        return 0.0
    s = sorted(vals)
    k = min(len(s) - 1, int(round((p / 100) * (len(s) - 1))))
    return s[k]


def imprimir(a):
    print(f"=== AUDITORIA ===  {a['n_runs']} runs | {a['n_steps']} passos\n")

    print("[1] INVARIANTES (determinístico)")
    rotulos = {"forma": "forma do registro", "passos_contiguos": "passos contíguos",
               "limite_fisico": "limite físico das métricas", "higiene_rotulo": "higiene de rótulo",
               "classe_acao": "action_class<->tipo", "reward_recomputavel": "reward recomputável"}
    for k, nome in rotulos.items():
        v = a["invariantes"].get(k)
        if not v:
            continue
        marca = "OK " if v["ok"] == v["total"] else "!! "
        print(f"  {marca}{nome:32} {v['ok']}/{v['total']}")
    if a["falhas"]:
        print(f"  -> {len(a['falhas'])} falha(s); detalhe em auditoria/falhas.json")

    print("\n[2] DETECÇÃO  (verdadeiro-positivo por tipo | ativo = sob ataque)")
    for tipo, d in sorted(a["deteccao"].items()):
        n = d["tp"] + d["fn"]
        print(f"  {tipo:8} TP={d['tp']/n:.2f}  ({d['tp']}/{n} passos ativos)")
    fp = a["falso_positivo"]
    n = fp["fp"] + fp["tn"]
    taxa = fp["fp"] / n if n else 0.0
    print(f"  FALSO-POSITIVO (passos sem ataque): {taxa:.2f}  ({fp['fp']}/{n})"
          + ("   <- Snort disparando sozinho" if taxa > 0.05 else ""))

    print("\n[3] DISTRIBUIÇÃO da latência (s) por variante/fase  [p50 p90 p99 max]")
    for chave in sorted(a["fase_lat"]):
        vals = a["fase_lat"][chave]
        print(f"  {chave:12} p50={pct(vals,50):.4f} p90={pct(vals,90):.4f} "
              f"p99={pct(vals,99):.4f} max={max(vals):.4f}")
    print("  mordida (mediana durante - antes), por tipo:")
    for tipo, m in sorted(a["mordida"].items()):
        if m["antes"] and m["durante"]:
            d = statistics.median(m["durante"]) - statistics.median(m["antes"])
            print(f"    {tipo:8} {d:+.4f} s")
    if a["colapso"]:
        resumo = "  ".join(f"{v}={n}" for v, n in sorted(a["colapso"].items()))
        print(f"  colapsos (latência >=2.5s, dado válido): {resumo}")

    print("\n[4] REAÇÃO E CONTENÇÃO  (análogo ao tempo de reação do RIGOUROUS)")
    for var in sorted(a["reacao"]):
        passos = a["reacao"][var]
        contidos = [p for p in passos if p is not None]
        linha = f"  {var}: contido em {len(contidos)}/{len(passos)} runs"
        if contidos:
            linha += f" | mediana {statistics.median(contidos):.1f} passo(s) após início do ataque"
        print(linha)
    if a["dur_violacao"]:
        print("  duração da violação sob ataque (passos consecutivos):")
        for var in sorted(a["dur_violacao"]):
            d = a["dur_violacao"][var]
            if d:
                print(f"    {var}: mediana {statistics.median(d):.1f}  (max {max(d)})")
    if a["recuperacao"]:
        print("  recuperação após o ataque (SLA limpa na fase depois):")
        for var in sorted(a["recuperacao"]):
            r = a["recuperacao"][var]
            tot = r["sim"] + r["nao"]
            if tot:
                print(f"    {var}: {r['sim']}/{tot}")

    print("\n[5] AMOSTRA ESTRATIFICADA (1 run por tipo x variante) -> inspect_run")
    for chave, caminho in a["amostra"].items():
        print(f"  {chave:16} {caminho}")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("roots", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, default=Path("auditoria"))
    parser.add_argument("--amostra", action="store_true",
                        help="imprime só a matriz tipo x variante para o inspect_run")
    args = parser.parse_args()

    a = auditar(args.roots)
    if args.amostra:
        for chave, caminho in a["amostra"].items():
            print(f"{chave:16} {caminho}")
        return

    imprimir(a)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "audit.json").write_text(
        json.dumps(a, indent=2, ensure_ascii=False), encoding="utf8")
    if a["falhas"]:
        (args.output / "falhas.json").write_text(
            json.dumps(a["falhas"], indent=2, ensure_ascii=False), encoding="utf8")
    print(f"\nrelatório em {args.output}/audit.json")


if __name__ == "__main__":
    main()
