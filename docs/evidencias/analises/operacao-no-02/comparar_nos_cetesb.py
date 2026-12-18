"""Compara os dois nós com a estação Osasco da CETESB nas mesmas horas (11/11 a 14/11/2026).

O arquivo do QUALAR só vai até 14/11/2026 e não está no repositório; os valores da CETESB vêm da
coluna pm25_cetesb do comparacao_cetesb_pares.csv da rodada final (horas com média válida do nó 1).
As horas do nó são calculadas sobre o banco congelado de 24/11/2026 pela mesma função e regra do
compare_cetesb. Só entram as horas em que os dois nós e a CETESB têm valor. Uso (dentro de server/):
    python comparar_nos_cetesb.py BANCO PARES_CSV SAIDA_JSON SAIDA_CSV
"""
import hashlib
import json
import sys
from datetime import datetime, timezone

import pandas as pd

from app import db
from app.forecasting import MIN_SAMPLES
from scripts import compare_cetesb as cc

banco, pares, saida_json, saida_csv = sys.argv[1:5]
assert hashlib.sha256(open(banco, "rb").read()).hexdigest() == "aca6c296bfb38534894915d33887e4e18ce48f4a162ddb6ed870036dc8702dd6"
p = pd.read_csv(pares)
p["hora_utc"] = pd.to_datetime(p["hora_utc"], utc=True)
ref = p.drop_duplicates("hora_utc").set_index("hora_utc")["pm25_cetesb"].sort_index()
ini, fim = datetime(2026, 11, 11, 18, tzinfo=timezone.utc), datetime(2026, 11, 15, 3, tzinfo=timezone.utc)
conn = db.connect(banco, readonly=True)
try:
    quadros = {d: cc.paired(conn, d, ref, ini, fim, MIN_SAMPLES) for d in ("no-01", "no-02")}
finally:
    conn.close()
comuns = set(quadros["no-01"].hora_utc) & set(quadros["no-02"].hora_utc)
rel = {"janela_utc": [ini.isoformat(), fim.isoformat()], "horas_em_comum": len(comuns), "nos": {}}
saida = []
for d, q in quadros.items():
    q = q[q.hora_utc.isin(comuns)]
    rel["nos"][d] = cc.by_humidity(q, cc.HUMIDITY_LIMIT)
    saida.append(q)
json.dump(rel, open(saida_json, "w"), indent=2, ensure_ascii=False, allow_nan=False)
pd.concat(saida).to_csv(saida_csv, index=False)
print(json.dumps({d: rel["nos"][d]["total"] for d in rel["nos"]}, ensure_ascii=False), "horas em comum:", len(comuns))
