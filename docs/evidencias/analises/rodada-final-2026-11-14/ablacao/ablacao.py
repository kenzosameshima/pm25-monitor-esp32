"""Ablação do Ridge por grupo de variáveis (horizonte de 1 hora, nó 1, banco da rodada final).

Mesmo pipeline e mesmos hiperparâmetros da trilha fixa (alpha = 10, padronização, alvo = variação em relação à
persistência, validação progressiva de 7 dias e teste final de 80 h). Só muda o conjunto de variáveis:
  so_nivel     : PM2,5 da hora (pm25)
  lags_pm25    : pm25 e as defasagens 1, 2, 3, 6, 12 e 24 h
  lags_hora    : lags_pm25 + seno e cosseno da hora do dia
  lags_meteo   : lags_pm25 + umidade e temperatura
  completo     : todas as 11 variáveis (o modelo da rodada final)
  sem_lags     : pm25 + umidade, temperatura e hora do dia (sem as defasagens)
O 'completo' precisa reproduzir o RMSE do relatório (diferença < 1e-6). Para cada variante grava o ganho sobre
a persistência com intervalo de confiança por bootstrap em blocos de 6 h e Diebold-Mariano (incerteza_ganho.py)
e compara cada variante com o 'completo' pelo teste de Diebold-Mariano (d = erro² da variante − erro² do completo).
Uso (dentro de server/): python ABLACAO.py BANCO RELATORIO_JSON DISPOSITIVO PASTA_DE_SAIDA
"""
import json
import os
import sys

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "incerteza"))
import incerteza_ganho as ig  # noqa: E402
from app import db, forecasting  # noqa: E402
from scripts import train_forecast as tf  # noqa: E402

db_path, report_path, device, out_dir = sys.argv[1:5]
report = json.load(open(report_path, encoding="utf-8"))
assert tf.database_info(db_path)["sha256"] == report["database"]["sha256"], "hash diferente do relatório"
conn = db.connect(db_path, readonly=True)
try:
    frame = forecasting.dataset(conn, [device], forecasting.MIN_SAMPLES)
finally:
    conn.close()
assert len(frame) == report["rows"]
folds, final = tf.make_splits(frame.index, 7, 14, 7)

LAGS = [f"lag_{k}" for k in forecasting.LAGS]
HORA, METEO = ["hour_sin", "hour_cos"], ["humidity", "temperature"]
VARIANTES = {
    "so_nivel": ["pm25"],
    "lags_pm25": ["pm25", *LAGS],
    "lags_hora": ["pm25", *LAGS, *HORA],
    "lags_meteo": ["pm25", *LAGS, *METEO],
    "completo": ["pm25", *LAGS, *METEO, *HORA],
    "sem_lags": ["pm25", *METEO, *HORA],
}
assert VARIANTES["completo"] == [c for c in forecasting.FEATURES if c in VARIANTES["completo"]] and \
    set(VARIANTES["completo"]) == set(forecasting.FEATURES)
ALPHA = forecasting.DEFAULTS["ridge"]["alpha"]


def prever(train, test, cols):
    med = {c: float(train[c].median()) if train[c].notna().any() else 0.0 for c in cols if c in METEO}
    x = train[cols].fillna(med).to_numpy(float)
    y = (train["y"] - train["pm25"]).to_numpy(float)
    m = make_pipeline(StandardScaler(), Ridge(alpha=ALPHA)).fit(x, y)
    return np.maximum(0.0, test["pm25"].to_numpy(float) + m.predict(test[cols].fillna(med).to_numpy(float)))


partes = []
janelas = [(f"validacao_dobra_{i}", s, e) for i, (s, e) in enumerate(folds, 1)] + [("teste_final", final[0], final[1])]
for rotulo, s, e in janelas:
    train, test = tf.train_test(frame, s, e)
    d = {"hora": [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in test.index], "janela": rotulo, "no": device,
         "observado": test["y"].to_numpy(float), "persistencia": tf.predict_persistence(train, test)}
    for nome, cols in VARIANTES.items():
        d[nome] = prever(train, test, cols)
    d["ridge_pipeline"] = tf.predict_ridge(train, test, alpha=ALPHA)
    partes.append(pd.DataFrame(d))
out = pd.concat(partes, ignore_index=True)
for etapa, sub in (("validation", out[out.janela != "teste_final"]), ("test", out[out.janela == "teste_final"])):
    rmse = float(np.sqrt(np.mean((sub.observado - sub.completo) ** 2)))
    ref = report["results"]["Ridge"][etapa]["rmse"]
    assert abs(rmse - ref) < 1e-6, (etapa, rmse, ref)
    assert float(np.abs(sub.completo - sub.ridge_pipeline).max()) < 1e-9
print("completo reproduz o RMSE do relatório (validação e teste): OK")
os.makedirs(out_dir, exist_ok=True)
csv = os.path.join(out_dir, "previsoes_ablacao.csv")
out.drop(columns=["ridge_pipeline"]).to_csv(csv, index=False)

res = {}
for nome, prefixo in (("teste_final", "teste_final"), ("validacao", "validacao"), ("todas", None)):
    r = ig.analisar(csv, os.path.join(out_dir, f"ablacao_{nome}.json"), prefixo, list(VARIANTES))
    sub = out if prefixo is None else out[out.janela.str.startswith(prefixo)]
    sub = sub.sort_values("hora")
    obs = sub.observado.values
    dm = {}
    for v in VARIANTES:
        if v == "completo":
            continue
        d = (obs - sub[v].values) ** 2 - (obs - sub.completo.values) ** 2   # > 0: o completo erra menos
        s, p2, _ = ig.diebold_mariano(d)
        dm[v] = {"rmse": float(np.sqrt(np.mean((obs - sub[v].values) ** 2))), "estatistica": s, "p_bilateral": p2}
    json.dump(dm, open(os.path.join(out_dir, f"ablacao_{nome}_vs_completo.json"), "w"), indent=2)
    print(f"\njanela={nome} n={len(sub)}  RMSE da persistência = {np.sqrt(np.mean((obs - sub.persistencia.values) ** 2)):.3f}")
    for v in VARIANTES:
        x = r["modelos"][v]["rmse"]
        lo, hi = x["bloco_6h"]["ic95"]
        extra = f"  vs completo: p={dm[v]['p_bilateral']:.3f}" if v in dm else ""
        print(f"  {v:11} ganho {x['ganho']:+.4f}  IC6h [{lo:+.3f}, {hi:+.3f}]{extra}")
