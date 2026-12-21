"""Disponibilidade da transmissão do nó 1 (alvo do Quadro 8: >= 95% do tempo, sem intervalos acima de 15 min).

Lê o banco congelado em modo somente leitura. Para cada minuto da janela (09/10 a 14/11/2026, Brasília), conta
se houve leitura em ts_sensor. Um intervalo é uma sequência de minutos sem leitura (inclusive os trechos de borda,
antes da primeira e depois da última leitura). Disponibilidade = 1 - minutos em intervalos acima do limite / minutos
esperados. Uso: python disponibilidade_no-01.py CAMINHO_DO_BANCO.db [--device no-01] [--limite 15]
"""
import argparse
import datetime as dt
import json
import sqlite3

ap = argparse.ArgumentParser()
ap.add_argument("db")
ap.add_argument("--device", default="no-01")
ap.add_argument("--limite", type=int, default=15)
ap.add_argument("--inicio", default="2026-10-09T03:00:00+00:00")
ap.add_argument("--fim", default="2026-11-15T03:00:00+00:00")
a = ap.parse_args()

s = int(dt.datetime.fromisoformat(a.inicio).timestamp() // 60)
e = int(dt.datetime.fromisoformat(a.fim).timestamp() // 60)
con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
mins = set()
for (ts,) in con.execute("select ts_sensor from measurements where device_id=?", (a.device,)):
    m = int(dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() // 60)
    if s <= m < e:
        mins.add(m)
o = sorted(mins)
esp = e - s
gaps = [o[0] - s] + [b - a_ - 1 for a_, b in zip(o, o[1:])] + [e - o[-1] - 1]
acima = sorted((g for g in gaps if g > a.limite), reverse=True)
out = {
    "dispositivo": a.device, "limite_min": a.limite, "minutos_esperados": esp, "minutos_com_leitura": len(o),
    "completude": round(len(o) / esp, 4), "maior_lacuna_min": max(gaps),
    "intervalos_acima_do_limite": len(acima), "lacunas_acima_do_limite_min": acima,
    "minutos_em_intervalos_acima_do_limite": sum(acima),
    "disponibilidade": round(1 - sum(acima) / esp, 4),
}
print(json.dumps(out, ensure_ascii=False, indent=2))
