"""Sensibilidade do ganho do Ridge à regra de horas suspeitas, no conjunto comum de horas de avaliação (nó 1).

Na Tabela 11, cada regra exclui horas diferentes, e as horas excluídas saem também do conjunto de teste (66 a 115 horas).
Assim, a variação do ganho (+4,9% a +9,0%) mistura dois efeitos: a regra (que muda os dados de treino e as defasagens) e
a composição das horas avaliadas. Este script separa os dois: treina cada regra como antes (mesma trilha: teste final de 7
dias, dobras de 7 dias, alpha 10) e mede o ganho do Ridge sobre a persistência apenas nas horas que as sete regras avaliam
em comum (interseção dos índices de teste e de cada dobra de validação).
O ganho na própria série de cada regra é recalculado e conferido contra a Tabela 11 (regra atual: +7,79%, 80 horas).
IC de 95% por bootstrap em blocos móveis de 6 horas (10 000 reamostragens, semente fixa), sobre as horas comuns em ordem
cronológica (blocos podem atravessar lacunas da interseção; é uma aproximação).

Uso (dentro de server/): python ../docs/evidencias/analises/rodada-final-2026-11-14/horas-suspeitas/horas_suspeitas_conjunto_comum.py BANCO_RODADA_FINAL PASTA_SAIDA
"""
import hashlib, json, os, sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd

for _f in (sys.stdout, sys.stderr):
    if hasattr(_f, "reconfigure"):
        _f.reconfigure(encoding="utf-8")  # console do Windows em cp932/cp1252 quebra em acentos
sys.path.insert(0, os.getcwd())
from app import analytics, db, forecasting
from scripts import train_forecast as tf

db1, out = sys.argv[1:3]
HASH1 = "5d0895330af48518807fcb635ac623579b85250787852730ae94048ffc5a2bd5"
assert hashlib.sha256(open(db1, "rb").read()).hexdigest() == HASH1, "banco diferente do congelado de 14/11/2026"
os.makedirs(out, exist_ok=True)
UTC = timezone.utc
S, E = datetime(2026, 10, 9, 3, tzinfo=UTC), datetime(2026, 11, 15, 3, tzinfo=UTC)
conn = db.connect(db1, readonly=True)
SEMENTE, BLOCO, REAMOSTRAGENS = 20261114, 6, 10000


def hourly(c, nodes, s, e, **patch):
    old = {k: getattr(analytics, k) for k in patch}
    for k, v in patch.items():
        setattr(analytics, k, v)
    try:
        return analytics.hourly_means(c, s, e, nodes, drop_suspect=False)
    finally:
        for k, v in old.items():
            setattr(analytics, k, v)


REGRAS = {
    "atual (leituras < 0,5 em 25% ou média < 1,0)": dict(SUSPECT_LOW_PM25=0.5, SUSPECT_LOW_SHARE=0.25, SUSPECT_MEAN_BELOW=1.0),
    "mais restritiva (< 0,25 em 50% ou média < 0,5)": dict(SUSPECT_LOW_PM25=0.25, SUSPECT_LOW_SHARE=0.5, SUSPECT_MEAN_BELOW=0.5),
    "mais ampla (< 1,0 em 25% ou média < 2,0)": dict(SUSPECT_LOW_PM25=1.0, SUSPECT_LOW_SHARE=0.25, SUSPECT_MEAN_BELOW=2.0),
    "ainda mais ampla (< 2,0 em 25% ou média < 3,0)": dict(SUSPECT_LOW_PM25=2.0, SUSPECT_LOW_SHARE=0.25, SUSPECT_MEAN_BELOW=3.0),
    "só pela média (média < 1,0)": dict(SUSPECT_LOW_PM25=0.5, SUSPECT_LOW_SHARE=9.0, SUSPECT_MEAN_BELOW=1.0),
    "atual, só episódios de 3 h ou mais": dict(SUSPECT_LOW_PM25=0.5, SUSPECT_LOW_SHARE=0.25, SUSPECT_MEAN_BELOW=1.0, _min_ep=3),
    "sem exclusão": dict(_nenhuma=True),
}


def mascara(patch):
    p = dict(patch)
    nenhuma, min_ep = p.pop("_nenhuma", False), p.pop("_min_ep", 1)
    hh = hourly(conn, ["no-01"], S, E, **p).set_index("hora")
    m = hh.suspeita.astype(bool)
    if nenhuma:
        m = m & False
    elif min_ep > 1:
        gr = (m.astype(int).diff() != 0).cumsum()
        comp = m.groupby(gr).transform("size")
        m = m & (comp >= min_ep)
    return hh, m


def frame_para(hh, m):
    x = hh[["pm25", "humidity", "temperature", "n"]].copy()
    x.loc[m, ["pm25", "humidity", "temperature"]] = np.nan
    x.index.name = "ts"
    return forecasting._features(x, "no-01").dropna(subset=[*forecasting._REQUIRED, "y"])


def rmse(a, b):
    return float(np.sqrt(np.mean((np.asarray(a) - np.asarray(b)) ** 2)))


def ganho(o, pe, pr):
    return 1 - rmse(o, pr) / rmse(o, pe)


# previsões de cada regra, indexadas por hora
PREV = {}
for nome, patch in REGRAS.items():
    hh, m = mascara(patch)
    frame = frame_para(hh, m)
    folds, final = tf.make_splits(frame.index, 7, 14, 7)
    v = []
    for s0, e0 in folds:
        tr, te = tf.train_test(frame, s0, e0)
        v.append(pd.DataFrame({"y": te.y.to_numpy(float), "pers": tf.predict_persistence(tr, te),
                               "ridge": tf.predict_ridge(tr, te, alpha=10.0)}, index=te.index))
    tr, te = tf.train_test(frame, *final)
    t = pd.DataFrame({"y": te.y.to_numpy(float), "pers": tf.predict_persistence(tr, te),
                      "ridge": tf.predict_ridge(tr, te, alpha=10.0)}, index=te.index)
    PREV[nome] = {"validacao": pd.concat(v), "teste": t, "suspeitas": int(m.sum())}
    print(nome, "ok", flush=True)

comum = {}
for janela in ("validacao", "teste"):
    idx = None
    for nome in REGRAS:
        i = PREV[nome][janela].index
        idx = i if idx is None else idx.intersection(i)
    comum[janela] = idx.sort_values()
    print("horas comuns", janela, len(comum[janela]))

rng = np.random.default_rng(SEMENTE)


def ic_bloco(o, pe, pr, L=BLOCO, B=REAMOSTRAGENS):
    n = len(o)
    nb = int(np.ceil(n / L))
    gs = np.empty(B)
    for b in range(B):
        ini = rng.integers(0, n - L + 1, nb)
        ix = (ini[:, None] + np.arange(L)).ravel()[:n]
        gs[b] = ganho(o[ix], pe[ix], pr[ix])
    return [float(np.percentile(gs, 2.5)), float(np.percentile(gs, 97.5))]


linhas = []
for nome in REGRAS:
    r = {"regra": nome, "horas_suspeitas": PREV[nome]["suspeitas"]}
    for janela in ("validacao", "teste"):
        d = PREV[nome][janela]
        r[f"{janela}_propria"] = {"n": int(len(d)), "ganho": ganho(d.y, d.pers, d.ridge), "rmse_persistencia": rmse(d.y, d.pers)}
        c = d.loc[comum[janela]]
        o, pe, pr = c.y.to_numpy(), c.pers.to_numpy(), c.ridge.to_numpy()
        r[f"{janela}_comum"] = {"n": int(len(c)), "ganho": ganho(o, pe, pr), "rmse_persistencia": rmse(o, pe),
                                "rmse_ridge": rmse(o, pr), "ic95_blocos6h": ic_bloco(o, pe, pr)}
    linhas.append(r)
    print(nome, {k: (round(v["ganho"], 4), v["n"]) for k, v in r.items() if isinstance(v, dict)}, flush=True)

atual = linhas[0]["teste_propria"]
assert abs(atual["ganho"] - 0.0779) < 5e-4 and atual["n"] == 80, "a regra atual precisa reproduzir o teste final"
for r in linhas:
    pass
g = {j: [r[f"{j}_comum"]["ganho"] for r in linhas] for j in ("validacao", "teste")}
g_prop = {j: [r[f"{j}_propria"]["ganho"] for r in linhas] for j in ("validacao", "teste")}
resumo = {j: {"comum_min": min(g[j]), "comum_max": max(g[j]), "propria_min": min(g_prop[j]), "propria_max": max(g_prop[j]),
              "horas_comuns": int(len(comum[j]))} for j in g}
saida = {"banco_sha256": HASH1, "semente_bootstrap": SEMENTE, "bloco_h": BLOCO, "reamostragens": REAMOSTRAGENS,
         "resumo": resumo, "regras": linhas,
         "script_sha256": hashlib.sha256(open(__file__, "rb").read()).hexdigest()}
with open(os.path.join(out, "horas_suspeitas_conjunto_comum.json"), "w", encoding="utf-8") as f:
    json.dump(saida, f, indent=2, ensure_ascii=False)
print(json.dumps(resumo, indent=1))
print("ok")
