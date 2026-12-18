"""Validação prospectiva das versões em produção (previsões gravadas pelo job horário).

Lê a tabela forecasts do banco congelado de 24/11/2026, monta, para um nó, as horas em que existem
observação, persistência e as previsões em tempo real (não retroativas) de ridge v0, ridge v1 e dos três
modelos v2, e grava o CSV dessas horas. As observações e a persistência vêm de
app.analytics.forecast_comparison, a mesma rotina do painel e da avaliação prospectiva do ridge v0.
As versões v2 foram treinadas com dados até 15/11/2026 01:00 UTC; as previsões v2 em tempo real começam
em 15/11/2026 04:00 UTC. Versões "-retro" não entram.
Uso (dentro de server/): python validacao_prospectiva.py BANCO NO SAIDA_CSV
"""
import hashlib
import sys
from datetime import datetime, timezone

import pandas as pd

from app import analytics, db

banco, no, saida = sys.argv[1:4]
SHA256 = "aca6c296bfb38534894915d33887e4e18ce48f4a162ddb6ed870036dc8702dd6"
h = hashlib.sha256(open(banco, "rb").read()).hexdigest()
assert h == SHA256, h
conn = db.connect(banco, readonly=True)
serie = analytics.forecast_comparison(conn, no, datetime(2026, 11, 24, 3, 10, tzinfo=timezone.utc), hours=24 * 10).series
cols = {"observado": "observado", "persistencia": "persistencia", "ridge v0": "ridge_v0", "ridge v1": "ridge_v1",
        "ridge v2": "ridge_v2", "gboost v2": "gboost_v2", "mlp v2": "mlp_v2"}
df = serie[list(cols)].rename(columns=cols)
df = df[df.index >= pd.Timestamp("2026-11-15T04:00:00Z")].dropna()
df.insert(0, "no", no)
df.insert(0, "janela", "prospectiva_v2")
df.index = [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in df.index]
df.index.name = "hora"
df.to_csv(saida)
print(f"{no}: {len(df)} horas comuns, de {df.index.min()} a {df.index.max()}; banco sha256 conferido")
