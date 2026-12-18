"""Métricas por dobra de validação (e do teste) da rodada final, sem regravar nada.

Reusa as funções de scripts.train_forecast (make_splits, train_test, predict_*, metrics) com os
mesmos hiperparâmetros gravados nos previsao.json. Abre o banco congelado só para leitura e grava
a saída num diretório à parte. Confere, no fim, se a concatenação das dobras reproduz os números
de validação e teste gravados no relatório (critério: diferença absoluta < 1e-9).

Uso: python per_fold.py BANCO RELATORIO_JSON DISPOSITIVOS SAIDA_JSON
"""
import json
import sys

import numpy as np

from app import db, forecasting
from scripts import train_forecast as tf

db_path, report_path, devices, out_path = sys.argv[1:5]
devices = devices.split(",")
report = json.load(open(report_path, encoding="utf-8"))
assert tf.database_info(db_path)["sha256"] == report["database"]["sha256"], "hash diferente do relatório"

conn = db.connect(db_path, readonly=True)
try:
    frame = forecasting.dataset(conn, devices, forecasting.MIN_SAMPLES)
finally:
    conn.close()
assert len(frame) == report["rows"], (len(frame), report["rows"])
folds, final = tf.make_splits(frame.index, 7, 14, 7)
assert len(folds) == report["folds"]

d = forecasting.DEFAULTS
base_kw = dict(alpha=d["ridge"]["alpha"], seed=42, learning_rate=d["gboost"]["learning_rate"],
               max_iter=d["gboost"]["max_iter"], max_leaf_nodes=d["gboost"]["max_leaf_nodes"],
               min_samples_leaf=d["gboost"]["min_samples_leaf"], hidden=tuple(d["mlp"]["hidden"]),
               lr=d["mlp"]["lr"], epochs=d["mlp"]["epochs"], batch_size=d["mlp"]["batch_size"],
               patience=d["mlp"]["patience"])
best = report["tuned"]["best"]
tuned_kw = {**base_kw, **{n: v for p in best.values() for n, v in tf._as_kwargs(p).items()}}
predictors = {"Ridge": tf.predict_ridge, "Gradient boosting": tf.predict_gboost, "MLP": tf.predict_mlp}
SEEDS = [42, 43, 44, 45, 46]


def windows():
    for i, (s, e) in enumerate(folds, 1):
        yield f"dobra {i}", s, e
    yield "teste", final[0], final[1]


def run(kw):
    """{janela: {modelo: métricas}}, com as previsões guardadas para reconstituir o agregado."""
    out, raw = {}, {}
    for label, s, e in windows():
        train, test = tf.train_test(frame, s, e)
        y, p = test["y"].to_numpy(float), tf.predict_persistence(train, test)
        entry = {"inicio": str(s), "fim": str(e), "horas_treino": len(train), "horas": len(test),
                 "Persistência": tf.metrics(y, p, p)}
        raw[label] = {"y": y, "p": p}
        for name, fn in predictors.items():
            if name == "MLP":
                per = []
                for seed in SEEDS:
                    pred = fn(train, test, **{**kw, "seed": seed})
                    per.append(tf.metrics(y, pred, p))
                    raw[label][f"MLP{seed}"] = pred
                rm = [m["rmse"] for m in per]
                sk = [m["skill"] for m in per]
                entry["MLP"] = {"por_semente": per, "rmse_media": float(np.mean(rm)),
                                "rmse_desvio": float(np.std(rm, ddof=1)), "skill_media": float(np.mean(sk)),
                                "skill_desvio": float(np.std(sk, ddof=1)),
                                "skill_positivo_em_todas_as_sementes": all(v > 0 for v in sk),
                                "skill_negativo_em_todas_as_sementes": all(v < 0 for v in sk)}
            else:
                pred = fn(train, test, **kw)
                entry[name] = tf.metrics(y, pred, p)
                raw[label][name] = pred
        out[label] = entry
    return out, raw


def check(raw, stored):
    """Reconstitui validação (dobras concatenadas) e teste e compara com o relatório."""
    diffs = []
    fold_labels = [f"dobra {i}" for i in range(1, len(folds) + 1)]
    y = np.concatenate([raw[f]["y"] for f in fold_labels])
    p = np.concatenate([raw[f]["p"] for f in fold_labels])
    for name in ["Ridge", "Gradient boosting"]:
        v = tf.metrics(y, np.concatenate([raw[f][name] for f in fold_labels]), p)
        t = tf.metrics(raw["teste"]["y"], raw["teste"][name], raw["teste"]["p"])
        diffs += [abs(v["rmse"] - stored[name]["validation"]["rmse"]), abs(t["rmse"] - stored[name]["test"]["rmse"])]
    for i, seed in enumerate(SEEDS):
        v = tf.metrics(y, np.concatenate([raw[f][f"MLP{seed}"] for f in fold_labels]), p)
        t = tf.metrics(raw["teste"]["y"], raw["teste"][f"MLP{seed}"], raw["teste"]["p"])
        ref = stored["MLP"]["seeds"]["per_seed"][i]
        diffs += [abs(v["rmse"] - ref["validation"]["rmse"]), abs(t["rmse"] - ref["test"]["rmse"])]
    return max(diffs)


result = {"banco": db_path, "sha256": report["database"]["sha256"], "dispositivos": devices, "linhas": len(frame)}
for track, kw, stored in (("fixa", base_kw, report["results"]), ("ajustada", tuned_kw, report["tuned"]["results"])):
    per_window, raw = run(kw)
    result[track] = {"hiperparametros": {k: list(v) if isinstance(v, tuple) else v for k, v in kw.items()},
                     "janelas": per_window, "max_dif_rmse_vs_relatorio": check(raw, stored)}
    print(track, "max |dif| RMSE vs relatório:", result[track]["max_dif_rmse_vs_relatorio"])
    for label, e in per_window.items():
        line = f"  {label:8} {e['inicio'][:16]} a {e['fim'][:16]}  horas={e['horas']:4}  persist={e['Persistência']['rmse']:.3f}"
        for name in ["Ridge", "Gradient boosting"]:
            line += f"  {name}={e[name]['rmse']:.3f} ({e[name]['skill']:+.4f})"
        m = e["MLP"]
        line += (f"  MLP={m['rmse_media']:.3f}±{m['rmse_desvio']:.3f} ({m['skill_media']:+.4f}±{m['skill_desvio']:.4f};"
                 f" todas+={m['skill_positivo_em_todas_as_sementes']})")
        print(line)

with open(out_path, "w", encoding="utf-8") as fh:
    json.dump(result, fh, ensure_ascii=False, indent=2)
print("gravado:", out_path)
