"""Lacunas longas de leitura e ciclo de reinícios do nó 2 (banco congelado de 11 a 23/11/2026).

Uso: python lacunas_e_reinicios_no-02.py CAMINHO_DO_BANCO.db > lacunas_e_reinicios_no-02.txt
Só leitura. Não depende do código do servidor.
"""
import hashlib, sqlite3, sys, datetime as dt

CAMINHO = sys.argv[1]
SHA256 = "aca6c296bfb38534894915d33887e4e18ce48f4a162ddb6ed870036dc8702dd6"
h = hashlib.sha256(open(CAMINHO, "rb").read()).hexdigest()
assert h == SHA256, f"hash diferente: {h}"
print("SHA-256 do banco conferido:", h)

c = sqlite3.connect(f"file:{CAMINHO}?mode=ro&immutable=1", uri=True)
p = lambda s: dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")
rows = c.execute("select ts_sensor,boot_id,uptime_s from measurements "
                 "where device_id='no-02' order by ts_sensor").fetchall()

print("\nLacunas de leitura acima de 6 h (horário UTC, pelo relógio do sensor):")
for a, b in zip(rows, rows[1:]):
    d = (p(b[0]) - p(a[0])).total_seconds() / 3600
    if d > 6:
        print(f"  {d:6.1f} h: última {a[0]} (boot {a[1]}) -> primeira {b[0]} (boot {b[1]}, uptime {b[2]} s)")

print("\nCiclo de reinícios de 22/10/2026 (um boot_id por linha):")
q = ("select boot_id,min(ts_sensor),max(ts_sensor),count(*),max(uptime_s) from measurements "
     "where device_id='no-02' and ts_sensor between '2026-10-22T09:00:00Z' and '2026-10-22T16:00:00Z' "
     "group by boot_id order by min(ts_sensor)")
ciclo = c.execute(q).fetchall()
for r in ciclo:
    print("  boot", r[0], r[1], "->", r[2], "leituras:", r[3], "uptime máx.:", r[4], "s")
curtos = [r for r in ciclo if r[3] <= 14]
print(f"  {len(curtos)} inicializações com no máximo 14 leituras (uptime máximo ~870 s, ou seja, ~15 min)")
