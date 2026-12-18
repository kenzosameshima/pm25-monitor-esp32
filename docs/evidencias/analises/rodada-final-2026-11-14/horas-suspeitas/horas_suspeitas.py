"""Validação estatística e física da regra de horas suspeitas e sensibilidade da análise (nó 1, rodada final).

Regra em vigor (app/analytics.py, ADR 0004): hora com pelo menos 25% das leituras de PM2,5 abaixo de 0,5 µg/m³,
ou com média abaixo de 1,0 µg/m³. Esta análise não muda a regra; mede o que ela separa e quanto as conclusões
dependem dela. Partes:
  A  caracterização: episódios, hora do dia, relação com reinícios, leituras iguais a zero por tipo de hora e
     leituras zero por faixa de média horária (a regra separa uma população distinta ou corta um contínuo?);
  B  referência externa (CETESB): a estação nas horas suspeitas e o resíduo do nó contra a reta ajustada nas válidas;
  C  nó 2 lado a lado: as horas suspeitas do nó 2 nas leituras do nó 1 (piso em zero por viés negativo);
  D  sensibilidade: regras alternativas, comparação com a CETESB e ganho do Ridge sobre a persistência.
Uso (dentro de server/): python horas_suspeitas.py BANCO_RODADA_FINAL PARES_CETESB_COM_SUSPEITAS.csv BANCO_CONCORDANCIA PASTA
"""
import hashlib, json, os, sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from scipy import stats

from app import analytics, db, forecasting
from scripts import compare_cetesb as cc
from scripts import train_forecast as tf

db1, pares_csv, db2, out = sys.argv[1:5]
HASH1 = "5d0895330af48518807fcb635ac623579b85250787852730ae94048ffc5a2bd5"
HASH2 = "aca6c296bfb38534894915d33887e4e18ce48f4a162ddb6ed870036dc8702dd6"
for caminho, h in ((db1, HASH1), (db2, HASH2)):
    assert hashlib.sha256(open(caminho, "rb").read()).hexdigest() == h, caminho
os.makedirs(out, exist_ok=True)
UTC = timezone.utc
S, E = datetime(2026, 10, 9, 3, tzinfo=UTC), datetime(2026, 11, 15, 3, tzinfo=UTC)   # janela da rodada final (Brasília)
conn = db.connect(db1, readonly=True)
conn2 = db.connect(db2, readonly=True)
R = {}


def hourly(c, nodes, s, e, **patch):
    old = {k: getattr(analytics, k) for k in patch}
    for k, v in patch.items():
        setattr(analytics, k, v)
    try:
        return analytics.hourly_means(c, s, e, nodes, drop_suspect=False)
    finally:
        for k, v in old.items():
            setattr(analytics, k, v)


# ------------------------------------------------------------------ A
h = hourly(conn, ["no-01"], S, E).set_index("hora")
raw = pd.read_sql("select ts_sensor,boot_id,pm1,pm25,pm10,pm25_cf1,quality from measurements where device_id='no-01' order by ts_sensor", conn)
raw["ts"] = pd.to_datetime(raw.ts_sensor, utc=True)
raw = raw[(raw.ts >= S) & (raw.ts < E) & (raw.quality == "ok")].copy()
raw["hora"] = raw.ts.dt.floor("h")
sus = h.suspeita.astype(bool)
grp = (sus.astype(int).diff() != 0).cumsum()
eps = [g for _, g in h.groupby(grp) if g.suspeita.iloc[0]]
firsts = raw.groupby("boot_id").ts.min()
boot_h = set(firsts.dt.floor("h"))
perto = pd.Series([(x in boot_h) or ((x - pd.Timedelta(hours=1)) in boot_h) for x in h.index], index=h.index)
inicio_perto = sum(((g.index[0] in boot_h) or ((g.index[0] - pd.Timedelta(hours=1)) in boot_h)) for g in eps)
raw = raw.merge(h[["suspeita", "pm25"]].rename(columns={"pm25": "media_h"}).reset_index(), on="hora")
raw["tres0"] = (raw.pm1 == 0) & (raw.pm25 == 0) & (raw.pm10 == 0)
por_tipo = raw.groupby("suspeita").agg(leituras=("pm25", "size"), pm25_zero=("pm25", lambda s: float((s == 0).mean())),
                                       tres_canais_zero=("tres0", "mean"), cf1_zero=("pm25_cf1", lambda s: float((s == 0).mean())))
bins = [0, 0.5, 1, 2, 3, 5, 10, 20, 1e9]
raw["faixa"] = pd.cut(raw.media_h, bins, right=False)
faixas = raw.groupby("faixa", observed=True).agg(horas=("hora", "nunique"), leituras=("pm25", "size"),
                                                 pm25_zero=("pm25", lambda s: float((s == 0).mean())),
                                                 horas_suspeitas=("suspeita", lambda s: int(s.groupby(raw.loc[s.index, "hora"]).first().sum())))
faixas.index = [str(i) for i in faixas.index]
R["A"] = {
    "horas": int(len(h)), "suspeitas": int(sus.sum()), "validas": int((~sus & h.pm25.notna()).sum()),
    "episodios": len(eps), "duracoes_h": sorted((len(g) for g in eps), reverse=True),
    "suspeitas_por_hora_do_dia_utc": {int(k): int(v) for k, v in h[sus].index.hour.value_counts().sort_index().items()},
    "umidade_media_suspeitas_validas": [float(h[sus].humidity.mean()), float(h[~sus].humidity.mean())],
    "temperatura_media_suspeitas_validas": [float(h[sus].temperature.mean()), float(h[~sus].temperature.mean())],
    "reinicios": int(len(firsts)), "episodios_iniciados_na_hora_de_reinicio_ou_seguinte": int(inicio_perto),
    "fracao_de_todas_as_horas_nessa_condicao": float(perto.mean()),
    "horas_suspeitas_na_hora_de_reinicio_ou_seguinte": int(perto[sus].sum()),
    "leituras_por_tipo_de_hora": json.loads(por_tipo.round(4).reset_index().to_json(orient="records")),
    "leituras_por_faixa_da_media_horaria": json.loads(faixas.round(4).reset_index(names="faixa").to_json(orient="records")),
    "menor_media_horaria_fora_das_suspeitas": float(h[~sus].pm25.min()),
}
print("A:", json.dumps({k: v for k, v in R["A"].items() if k not in ("leituras_por_faixa_da_media_horaria",)}, ensure_ascii=False)[:1500])
print(faixas.round(4).to_string())

# ------------------------------------------------------------------ B
pr = pd.read_csv(pares_csv)
pr["hora"] = pd.to_datetime(pr.hora_utc, utc=True)
v, s_ = pr[~pr.suspeita], pr[pr.suspeita]
slope, inter, r, _, _ = stats.linregress(v.pm25_cetesb, v.pm25_no)
res_v = v.pm25_no - (inter + slope * v.pm25_cetesb)
res_s = s_.pm25_no - (inter + slope * s_.pm25_cetesb)
p5, p1 = np.percentile(res_v, [5, 1])
mw = stats.mannwhitneyu(s_.pm25_cetesb, v.pm25_cetesb, alternative="two-sided")
tab = [[int((s_.pm25_cetesb >= 10).sum()), int((s_.pm25_cetesb < 10).sum())], [int((v.pm25_cetesb >= 10).sum()), int((v.pm25_cetesb < 10).sum())]]
fisher = stats.fisher_exact(tab)
R["B"] = {
    "pares_validos": int(len(v)), "pares_suspeitos": int(len(s_)),
    "cetesb_media_validas": float(v.pm25_cetesb.mean()), "cetesb_media_suspeitas": float(s_.pm25_cetesb.mean()),
    "cetesb_mediana_suspeitas": float(s_.pm25_cetesb.median()), "cetesb_max_suspeitas": float(s_.pm25_cetesb.max()),
    "cetesb_ge10_suspeitas": [int(tab[0][0]), int(len(s_))], "cetesb_ge10_validas": [int(tab[1][0]), int(len(v))],
    "mann_whitney_p_cetesb_suspeitas_vs_validas": float(mw.pvalue), "fisher_ge10_p": float(fisher[1]),
    "reta_validas": {"inclinacao": float(slope), "intercepto": float(inter), "r": float(r), "dp_residuo": float(res_v.std())},
    "no_media_suspeitas": float(s_.pm25_no.mean()), "no_esperado_pela_reta_nas_suspeitas": float((inter + slope * s_.pm25_cetesb).mean()),
    "residuo_medio_suspeitas": float(res_s.mean()), "residuo_medio_validas": float(res_v.mean()),
    "suspeitas_com_residuo_abaixo_do_p5_das_validas": [int((res_s < p5).sum()), int(len(res_s))],
    "suspeitas_com_residuo_abaixo_do_p1_das_validas": [int((res_s < p1).sum()), int(len(res_s))],
    "teste_binomial_p5": float(stats.binomtest(int((res_s < p5).sum()), len(res_s), 0.05, alternative="greater").pvalue),
}
print("B:", json.dumps(R["B"], ensure_ascii=False))

# ------------------------------------------------------------------ C
S2, E2 = datetime(2026, 11, 12, 3, tzinfo=UTC), datetime(2026, 11, 24, 3, tzinfo=UTC)
g = hourly(conn2, ["no-01", "no-02"], S2, E2)
a = g[g.device_id == "no-01"].set_index("hora")
b = g[g.device_id == "no-02"].set_index("hora")
j = a[["pm25", "suspeita"]].join(b[["pm25", "suspeita"]], lsuffix="_1", rsuffix="_2", how="inner")
ambos = j[~j.suspeita_1.astype(bool) & ~j.suspeita_2.astype(bool) & j.pm25_1.notna() & j.pm25_2.notna()]
sl2, in2, r2, _, _ = stats.linregress(ambos.pm25_1, ambos.pm25_2)
sus2 = j[j.suspeita_2.astype(bool) & j.pm25_1.notna()]
esperado = np.maximum(0.0, in2 + sl2 * sus2.pm25_1)
pct_no1 = [float((a[~a.suspeita.astype(bool)].pm25.dropna() <= x).mean()) for x in sus2.pm25_1]
R["C"] = {
    "horas_suspeitas_no2": int(b.suspeita.astype(bool).sum()), "horas_suspeitas_no1": int(a.suspeita.astype(bool).sum()),
    "horas_suspeitas_no2_com_media_do_no1": int(len(sus2)),
    "reta_no2_em_funcao_do_no1_horas_validas_dos_dois": {"n": int(len(ambos)), "inclinacao": float(sl2), "intercepto": float(in2), "r": float(r2)},
    "no1_media_nas_suspeitas_do_no2": float(sus2.pm25_1.mean()), "no2_media_nas_suas_suspeitas": float(sus2.pm25_2.mean()),
    "no2_esperado_pela_reta_com_piso_em_zero": float(esperado.mean()),
    "percentil_medio_do_no1_nessas_horas_entre_as_suas_horas_validas": float(np.mean(pct_no1)),
    "no1_nessas_horas_abaixo_do_p10_das_suas_horas_validas": int(sum(x <= 0.10 for x in pct_no1)),
}
print("C:", json.dumps(R["C"], ensure_ascii=False))

# ------------------------------------------------------------------ D
cet = pr.set_index("hora").pm25_cetesb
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
    f = forecasting._features(x, "no-01").dropna(subset=[*forecasting._REQUIRED, "y"])
    return f


linhas = []
for nome, patch in REGRAS.items():
    hh, m = mascara(patch)
    valid = hh.pm25.where(~m)
    par = pd.concat([valid, cet], axis=1, keys=["no", "ref"]).dropna()
    ag = cc.agreement(par["no"], par["ref"])
    frame = frame_para(hh, m)
    folds, final = tf.make_splits(frame.index, 7, 14, 7)
    ih = {}
    obs, per, prd = [], [], []
    for s0, e0 in folds:
        tr, te = tf.train_test(frame, s0, e0)
        obs.append(te.y.to_numpy(float)); per.append(tf.predict_persistence(tr, te)); prd.append(tf.predict_ridge(tr, te, alpha=10.0))
    o, pe, pr_ = map(np.concatenate, (obs, per, prd))
    ih["validacao"] = float(1 - np.sqrt(np.mean((o - pr_) ** 2)) / np.sqrt(np.mean((o - pe) ** 2)))
    tr, te = tf.train_test(frame, *final)
    pe, pr_ = tf.predict_persistence(tr, te), tf.predict_ridge(tr, te, alpha=10.0)
    ih["teste"] = float(1 - np.sqrt(np.mean((te.y - pr_) ** 2)) / np.sqrt(np.mean((te.y - pe) ** 2)))
    ih["rmse_persistencia_teste"] = float(np.sqrt(np.mean((te.y - pe) ** 2)))
    dias = valid.groupby(valid.index.tz_convert("America/Sao_Paulo").date).agg(["mean", "count"])
    d24 = dias[dias["count"] == 24]["mean"]
    linhas.append({"regra": nome, "horas_suspeitas": int(m.sum()), "horas_validas": int(valid.notna().sum()),
                   "media_pm25": float(valid.mean()), "horas_acima_de_15": int((valid > 15).sum()),
                   "dias_24h_validos": int(len(d24)), "dias_acima_de_15": int((d24 > 15).sum()),
                   "pares_cetesb": int(ag["n"]) if "n" in ag else int(len(par)), "agreement": {k: (float(x) if isinstance(x, (int, float, np.floating)) else x) for k, x in ag.items()},
                   "linhas_do_dataset": int(len(frame)), "horas_de_teste": int(len(te)), "ridge_ih": ih})
    print(nome, linhas[-1]["horas_suspeitas"], linhas[-1]["horas_validas"], {k: round(x, 4) for k, x in ih.items()}, {k: (round(x, 3) if isinstance(x, float) else x) for k, x in ag.items()})
R["D"] = linhas
assert abs(R["D"][0]["ridge_ih"]["teste"] - 0.0779) < 5e-4 and R["D"][0]["horas_de_teste"] == 80, "a regra atual precisa reproduzir o teste final"
json.dump(R, open(os.path.join(out, "horas_suspeitas.json"), "w"), indent=2, ensure_ascii=False)
print("ok")
