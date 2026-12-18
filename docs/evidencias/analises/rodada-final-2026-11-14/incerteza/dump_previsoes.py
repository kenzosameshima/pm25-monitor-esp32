"""Grava as previsões horárias (validação progressiva e teste final) da trilha fixa da rodada final.

Reusa o pipeline de scripts.train_forecast com os hiperparâmetros do previsao.json (mesma lógica de
analise_por_dobra/per_fold.py). Abre o banco congelado só para leitura, confere o SHA-256 e confere
o RMSE recomposto de cada modelo com o relatório: exigência estrita (< 1e-6) só para o Ridge; as
diferenças dos demais (gradient boosting e MLP variam entre sistemas operacionais) ficam no JSON de conferência.
MLP: semente 42 (a de referência). Uso (dentro de server/):
    python dump_previsoes.py BANCO RELATORIO_JSON DISPOSITIVO SAIDA_CSV
"""
import json
import sys

import numpy as np
import pandas as pd

from app import db, forecasting
from scripts import train_forecast as tf

db_path, report_path, device, out_path = sys.argv[1:5]
report = json.load(open(report_path, encoding="utf-8"))
assert tf.database_info(db_path)["sha256"] == report["database"]["sha256"], "hash diferente do relatório"
conn = db.connect(db_path, readonly=True)
try:
    frame = forecasting.dataset(conn, [device], forecasting.MIN_SAMPLES)
finally:
    conn.close()
assert len(frame) == report["rows"]
folds, final = tf.make_splits(frame.index, 7, 14, 7)
d = forecasting.DEFAULTS
kw = dict(alpha=d["ridge"]["alpha"], seed=42, learning_rate=d["gboost"]["learning_rate"],
          max_iter=d["gboost"]["max_iter"], max_leaf_nodes=d["gboost"]["max_leaf_nodes"],
          min_samples_leaf=d["gboost"]["min_samples_leaf"], hidden=tuple(d["mlp"]["hidden"]),
          lr=d["mlp"]["lr"], epochs=d["mlp"]["epochs"], batch_size=d["mlp"]["batch_size"],
          patience=d["mlp"]["patience"])
parts = []
janelas = [(f"validacao_dobra_{i}", s, e) for i, (s, e) in enumerate(folds, 1)] + [("teste_final", final[0], final[1])]
for label, s, e in janelas:
    train, test = tf.train_test(frame, s, e)
    parts.append(pd.DataFrame({
        "hora": [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in test.index], "janela": label, "no": device,
        "observado": test["y"].to_numpy(float), "persistencia": tf.predict_persistence(train, test),
        "ridge": tf.predict_ridge(train, test, **kw), "gboost": tf.predict_gboost(train, test, **kw),
        "mlp": tf.predict_mlp(train, test, **kw)}))
out = pd.concat(parts, ignore_index=True)
val, te = out[out.janela != "teste_final"], out[out.janela == "teste_final"]
stored = report["results"]
conf = {}
for nome, chave in (("ridge", "Ridge"), ("gboost", "Gradient boosting"), ("mlp", "MLP")):
    for etapa, sub, k in (("validation", val, "validation"), ("test", te, "test")):
        rmse = float(np.sqrt(np.mean((sub.observado - sub[nome]) ** 2)))
        ref = stored[chave][k]["rmse"] if chave != "MLP" else stored[chave]["seeds"]["per_seed"][0][k]["rmse"]
        dif = abs(rmse - ref)
        conf[f"{nome}/{etapa}"] = {"rmse_aqui": rmse, "rmse_relatorio": ref, "dif_abs": dif}
        if nome == "ridge":
            assert dif < 1e-6, (nome, etapa, rmse, ref)
out.to_csv(out_path, index=False)
json.dump(conf, open(out_path.replace(".csv", "_conferencia.json"), "w"), indent=2)
print({k: round(v["dif_abs"], 6) for k, v in conf.items()})
print("previsões gravadas:", out_path, len(out), "linhas; conferência com o relatório: OK")
