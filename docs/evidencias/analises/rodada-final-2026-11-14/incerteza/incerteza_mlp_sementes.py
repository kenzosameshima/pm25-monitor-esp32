"""Incerteza do ganho da MLP sobre a persistência, semente a semente (sementes do relatório).

Reusa o pipeline de dump_previsoes.py: mesmo banco congelado (hash conferido), mesmas janelas e mesmos
hiperparâmetros; só muda a semente da MLP. Para cada semente grava o CSV de previsões e roda
incerteza_ganho.analisar (bootstrap em blocos de 1, 6 e 12 h e Diebold-Mariano) no teste final e em todas
as janelas. A semente de referência (primeira da lista) precisa reproduzir o RMSE do relatório.
Uso (dentro de server/):
    python incerteza_mlp_sementes.py BANCO RELATORIO_JSON DISPOSITIVO SAIDA_DIR
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # incerteza_ganho.py fica ao lado deste script
import incerteza_ganho as ig
from app import db, forecasting
from scripts import train_forecast as tf

db_path, report_path, device, out_dir = sys.argv[1:5]
os.makedirs(out_dir, exist_ok=True)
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
seeds = report["results"]["MLP"]["seeds"]["seeds"]          # 42..46
por_semente = report["results"]["MLP"]["seeds"]["per_seed"]
janelas = [(f"validacao_dobra_{i}", s, e) for i, (s, e) in enumerate(folds, 1)] + [("teste_final", final[0], final[1])]

resumo = {}
for seed, ref in zip(seeds, por_semente):
    kw = dict(seed=seed, hidden=tuple(d["mlp"]["hidden"]), lr=d["mlp"]["lr"], epochs=d["mlp"]["epochs"],
              batch_size=d["mlp"]["batch_size"], patience=d["mlp"]["patience"])
    parts = []
    for label, s, e in janelas:
        train, test = tf.train_test(frame, s, e)
        parts.append(pd.DataFrame({
            "hora": [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in test.index], "janela": label, "no": device,
            "observado": test["y"].to_numpy(float), "persistencia": tf.predict_persistence(train, test),
            "mlp": tf.predict_mlp(train, test, **kw)}))
    out = pd.concat(parts, ignore_index=True)
    csv = os.path.join(out_dir, f"previsoes_mlp_semente_{seed}.csv")
    out.to_csv(csv, index=False)
    # conferência com o relatório (por semente)
    conf = {}
    for etapa, sub in (("validation", out[out.janela != "teste_final"]), ("test", out[out.janela == "teste_final"])):
        rmse = float(np.sqrt(np.mean((sub.observado - sub.mlp) ** 2)))
        conf[etapa] = {"rmse_aqui": rmse, "rmse_relatorio": ref[etapa]["rmse"], "dif_abs": abs(rmse - ref[etapa]["rmse"])}
    if seed == seeds[0]:
        assert all(c["dif_abs"] < 1e-6 for c in conf.values()), ("semente de referência não reproduz", conf)
    r_te = ig.analisar(csv, os.path.join(out_dir, f"incerteza_mlp_semente_{seed}_teste_final.json"), "teste_final", ["mlp"])
    r_all = ig.analisar(csv, os.path.join(out_dir, f"incerteza_mlp_semente_{seed}_todas.json"), None, ["mlp"])
    resumo[seed] = {"conferencia": conf, "teste_final": r_te["modelos"]["mlp"], "todas": r_all["modelos"]["mlp"]}
    m = r_te["modelos"]["mlp"]
    print(f"semente {seed}: dif_rmse_relatorio val={conf['validation']['dif_abs']:.2e} teste={conf['test']['dif_abs']:.2e} | "
          f"teste RMSE {m['rmse']['ganho']:+.4f} b6=[{m['rmse']['bloco_6h']['ic95'][0]:+.3f},{m['rmse']['bloco_6h']['ic95'][1]:+.3f}] "
          f"DMq p={m['dm_quadratico']['p_bilateral']:.3f}")

json.dump(resumo, open(os.path.join(out_dir, "incerteza_mlp_sementes_resumo.json"), "w"), indent=2, ensure_ascii=False)
print("resumo gravado em", out_dir)
