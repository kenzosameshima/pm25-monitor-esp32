"""Incerteza do ganho preditivo sobre a persistência (horizonte de 1 hora).

Entrada: CSV de previsões (hora, janela, no, observado, persistencia, ridge, gboost, mlp).
Para cada modelo calcula o ganho (índice de habilidade) no RMSE e no MAE, o intervalo de confiança
de 95% por bootstrap em blocos móveis de 1, 6 e 12 horas (10 000 reamostragens, semente fixa) e o
teste de Diebold-Mariano com a correção de Harvey, Leybourne e Newbold para 1 passo à frente
(erro quadrático e erro absoluto; estatística t com n-1 graus de liberdade).
Uso: python incerteza_ganho.py ENTRADA.csv SAIDA.json [PREFIXO_DA_JANELA] [MODELOS]
  MODELOS: colunas de previsão separadas por vírgula (padrão: ridge,gboost,mlp).
  PREFIXO_DA_JANELA: filtra a coluna janela (ex.: teste_final, validacao); sem ele usa todas as linhas.
Linhas de janelas diferentes são concatenadas em ordem cronológica; os blocos podem atravessar o limite
entre janelas e as lacunas de horas, o que é uma simplificação.
"""
import json
import sys

import numpy as np
import pandas as pd
from scipy import stats

SEED, B = 20261218, 10000
MODELOS = ["ridge", "gboost", "mlp"]
BLOCOS = (1, 6, 12)


def ganho(obs, base, mod, perda):
    if perda == "rmse":
        return 1 - np.sqrt(np.mean((obs - mod) ** 2)) / np.sqrt(np.mean((obs - base) ** 2))
    return 1 - np.mean(np.abs(obs - mod)) / np.mean(np.abs(obs - base))


def indices(n, L, rng):
    k = int(np.ceil(n / L))
    ini = rng.integers(0, n - L + 1, size=k)
    return np.concatenate([np.arange(i, i + L) for i in ini])[:n]


def diebold_mariano(d, h=1):
    n = len(d)
    s = d.mean() / np.sqrt(np.mean((d - d.mean()) ** 2) / n)
    s *= np.sqrt((n + 1 - 2 * h + h * (h - 1) / n) / n)
    return float(s), float(2 * stats.t.sf(abs(s), n - 1)), float(stats.t.sf(s, n - 1))


def analisar(arq, saida, janela=None, modelos=None):
    df = pd.read_csv(arq)
    if janela:
        df = df[df.janela.str.startswith(janela)]
    df = df.sort_values("hora").reset_index(drop=True)
    obs, base, n = df.observado.values, df.persistencia.values, len(df)
    rng = np.random.default_rng(SEED)
    res = {"arquivo": arq, "janela": janela or "todas", "n": n, "semente": SEED, "reamostragens": B, "modelos": {}}
    for m in (modelos or MODELOS):
        mod, r = df[m].values, {}
        for perda in ("rmse", "mae"):
            r[perda] = {"ganho": float(ganho(obs, base, mod, perda))}
            for L in BLOCOS:
                v = np.array([ganho(obs[ix], base[ix], mod[ix], perda)
                              for ix in (indices(n, L, rng) for _ in range(B))])
                lo, hi = np.percentile(v, [2.5, 97.5])
                r[perda][f"bloco_{L}h"] = {"ic95": [float(lo), float(hi)], "prob_ganho_positivo": float(np.mean(v > 0))}
        for nome, d in (("quadratico", (obs - base) ** 2 - (obs - mod) ** 2), ("absoluto", np.abs(obs - base) - np.abs(obs - mod))):
            s, p2, p1 = diebold_mariano(d)
            r["dm_" + nome] = {"estatistica": s, "p_bilateral": p2, "p_unilateral": p1}
        dq = (obs - base) ** 2 - (obs - mod) ** 2
        top = np.argsort(dq)[-3:]
        resto = np.setdiff1d(np.arange(n), top)
        r["sem_3_maiores_diferencas"] = {
            "participacao_na_soma_da_diferenca_quadratica": float(dq[top].sum() / dq.sum()),
            "ganho_rmse": float(ganho(obs[resto], base[resto], mod[resto], "rmse"))}
        res["modelos"][m] = r
    json.dump(res, open(saida, "w"), indent=2, ensure_ascii=False)
    return res


if __name__ == "__main__":
    r = analisar(sys.argv[1], sys.argv[2], (sys.argv[3] if len(sys.argv) > 3 else "") or None,
                 sys.argv[4].split(",") if len(sys.argv) > 4 else None)
    print(f"janela={r['janela']} n={r['n']}")
    for m, v in r["modelos"].items():
        ics = " ".join(f"b{L}=[{v['rmse'][f'bloco_{L}h']['ic95'][0]:+.3f},{v['rmse'][f'bloco_{L}h']['ic95'][1]:+.3f}]" for L in BLOCOS)
        print(f"{m:7} RMSE {v['rmse']['ganho']:+.4f} {ics} DMq p={v['dm_quadratico']['p_bilateral']:.3f} | "
              f"MAE {v['mae']['ganho']:+.4f} b6=[{v['mae']['bloco_6h']['ic95'][0]:+.3f},{v['mae']['bloco_6h']['ic95'][1]:+.3f}] DMa p={v['dm_absoluto']['p_bilateral']:.3f}")
