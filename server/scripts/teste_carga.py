"""Teste de carga simples da API de ingestão.

Sobe uma instância própria da API (uvicorn, uma única worker) com banco, tokens e diretórios temporários, simula N nós
enviando leituras pelo contrato v1 e mede latência, vazão, erros e integridade dos dados. Não toca no banco real, no
.env nem em tokens reais, e apaga o que criou ao terminar.

Cenários, para cada N:
  ritmo   cada nó envia 1 leitura por intervalo (padrão 1 s = tempo real acelerado 60x, pois o nó real envia 1 por minuto)
  limite  cada nó envia sem pausa (laço fechado), para achar a vazão máxima do servidor
  backlog cada nó envia de uma vez um lote de 500 leituras (máximo do contrato), como após uma queda de rede

Depois confere: linhas no banco = leituras aceitas, reenvio idempotente (0 inseridas), integridade do SQLite.

Uso (no diretório server/, com o ambiente do servidor ativo):
    python scripts/teste_carga.py --saida ../docs/evidencias/analises/teste-carga
"""

import argparse
import hashlib
import json
import os
import platform
import secrets
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

for _f in (sys.stdout, sys.stderr):
    if hasattr(_f, "reconfigure"):
        _f.reconfigure(encoding="utf-8")  # console do Windows em cp932/cp1252 quebra em acentos

SERVER_DIR = Path(__file__).resolve().parents[1]
URL = "/v1/measurements"


def porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def novo_token() -> str:
    while True:
        t = "carga-" + secrets.token_urlsafe(24)
        if len(set(t)) >= 10 and len(t) >= 32:
            return t


def leitura(seq: int, ts: datetime, boot_id: int = 1) -> dict:
    return {"boot_id": boot_id, "seq": seq, "ts": ts.strftime("%Y-%m-%dT%H:%M:%SZ"), "pm25": 12.5, "pm1": 8.0,
            "pm10": 15.0, "pm25_cf1": 13.1, "temperature": 24.0, "humidity": 60.0, "pressure": 1013.0, "rssi": -60,
            "uptime_s": 600, "samples": 58}


def pct(v, p):
    if not v:
        return None
    v = sorted(v)
    return v[min(len(v) - 1, int(round(p / 100 * (len(v) - 1))))]


def resumo_lat(lat_ms):
    if not lat_ms:
        return {"n": 0}
    return {"n": len(lat_ms), "p50_ms": round(pct(lat_ms, 50), 1), "p95_ms": round(pct(lat_ms, 95), 1),
            "p99_ms": round(pct(lat_ms, 99), 1), "max_ms": round(max(lat_ms), 1),
            "media_ms": round(statistics.fmean(lat_ms), 1)}


class Servidor:
    def __init__(self, tmp: Path, n_max: int):
        self.tmp = tmp
        self.port = porta_livre()
        self.tokens = {f"no-{i:03d}": novo_token() for i in range(1, n_max + 1)}
        self.db = tmp / "carga.db"
        env = dict(os.environ)
        env.update({
            "PM25_ENV_FILE": str(tmp / "nao-existe.env"),
            "PM25_DB_PATH": str(self.db),
            "PM25_DEVICE_TOKENS": ",".join(f"{d}:{t}" for d, t in self.tokens.items()),
            "PM25_READ_TOKEN": "",
            "PM25_BACKUP_DIR": str(tmp / "backups"),
            "PM25_MODELS_DIR": str(tmp / "models"),
        })
        self.log = open(tmp / "uvicorn.log", "w")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(self.port),
             "--log-level", "warning"], cwd=SERVER_DIR, env=env, stdout=self.log, stderr=subprocess.STDOUT)
        self.base = f"http://127.0.0.1:{self.port}"
        self.cpu = None
        try:
            import psutil
            self.cpu = psutil.Process(self.proc.pid)
        except Exception:
            pass

    def esperar(self, timeout=60):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.proc.poll() is not None:
                raise RuntimeError("uvicorn terminou: " + (self.tmp / "uvicorn.log").read_text()[-800:])
            try:
                if httpx.get(self.base + "/health", timeout=2).status_code == 200:
                    return
            except Exception:
                time.sleep(0.3)
        raise RuntimeError("API não respondeu em 60 s")

    def parar(self):
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.log.close()


class Contador:
    def __init__(self):
        self.lock = threading.Lock()
        self.lat = []
        self.ok = 0
        self.erros = {}
        self.inseridas = 0
        self.duplicadas = 0
        self.enviadas = 0
        self.detalhes = {}

    def reg(self, status, dt_ms, ins=0, dup=0, n=0, detalhe=None):
        with self.lock:
            self.lat.append(dt_ms)
            self.enviadas += n
            if status == 201:
                self.ok += 1
                self.inseridas += ins
                self.duplicadas += dup
            else:
                self.erros[str(status)] = self.erros.get(str(status), 0) + 1
                if detalhe is not None and len(self.detalhes) < 5:
                    self.detalhes[detalhe] = self.detalhes.get(detalhe, 0) + 1


def enviar(cli, dev, tok, leituras, cont):
    t0 = time.perf_counter()
    try:
        r = cli.post(URL, json={"schema_version": "1", "device_id": dev, "readings": leituras},
                     headers={"Authorization": f"Bearer {tok}"})
        dt = (time.perf_counter() - t0) * 1000
        j = r.json() if r.status_code == 201 else {}
        cont.reg(r.status_code, dt, j.get("inserted", 0), j.get("duplicates", 0), len(leituras),
                 None if r.status_code == 201 else r.text[:120])
    except Exception as e:
        cont.reg(type(e).__name__, (time.perf_counter() - t0) * 1000, n=len(leituras), detalhe=str(e)[:120])


def cenario(srv, nos, modo, duracao, intervalo, seq_base):
    """Devolve (resumo, enviados) onde enviados = {dev: [leituras]} para o teste de reenvio."""
    cont = Contador()
    enviados = {d: [] for d in nos}
    parar_em = time.perf_counter() + duracao
    agora = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    cpu0 = srv.cpu.cpu_times() if srv.cpu else None

    def trabalhador(dev, k):
        tok = srv.tokens[dev]
        with httpx.Client(base_url=srv.base, timeout=60) as cli:
            seq = seq_base
            if modo == "backlog":
                ts0 = agora - timedelta(minutes=500)
                lote = [leitura(seq + j, ts0 + timedelta(minutes=j)) for j in range(500)]
                enviados[dev] += lote
                enviar(cli, dev, tok, lote, cont)
                return
            prox = time.perf_counter() + (k % 10) * intervalo / 10  # defasa os nós
            while time.perf_counter() < parar_em:
                if modo == "ritmo":
                    espera = prox - time.perf_counter()
                    if espera > 0:
                        time.sleep(espera)
                    prox += intervalo
                l = leitura(seq, agora - timedelta(minutes=1) + timedelta(seconds=seq % 50))
                seq += 1
                enviados[dev].append(l)
                enviar(cli, dev, tok, [l], cont)

    t0 = time.perf_counter()
    th = [threading.Thread(target=trabalhador, args=(d, k)) for k, d in enumerate(nos)]
    [t.start() for t in th]
    [t.join() for t in th]
    dur = time.perf_counter() - t0
    res = {"modo": modo, "nos": len(nos), "duracao_s": round(dur, 2), "requisicoes": len(cont.lat), "http_201": cont.ok,
           "erros": cont.erros, "detalhe_erros": cont.detalhes, "leituras_enviadas": cont.enviadas, "inseridas": cont.inseridas,
           "duplicadas": cont.duplicadas, "req_por_s": round(len(cont.lat) / dur, 1),
           "leituras_por_s": round(cont.enviadas / dur, 1), "latencia": resumo_lat(cont.lat)}
    if modo == "ritmo":
        res["intervalo_s"] = intervalo
        res["nos_equivalentes_tempo_real"] = round(len(cont.lat) / dur * 60)
    if cpu0 is not None:
        c1 = srv.cpu.cpu_times()
        res["cpu_servidor_s"] = round((c1.user + c1.system) - (cpu0.user + cpu0.system), 2)
        res["rss_servidor_mb"] = round(srv.cpu.memory_info().rss / 1e6, 1)
    return res, enviados


def contar(db):
    c = sqlite3.connect(db)
    try:
        return c.execute("SELECT COUNT(*) FROM measurements").fetchone()[0]
    finally:
        c.close()


def principal():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nos", default="2,10,50,100")
    ap.add_argument("--duracao", type=float, default=20, help="segundos por cenário ritmo/limite")
    ap.add_argument("--intervalo", type=float, default=1.0, help="s entre leituras de um nó no cenário ritmo")
    ap.add_argument("--saida", default="teste-carga-saida")
    a = ap.parse_args()
    ns = [int(x) for x in a.nos.split(",")]
    saida = Path(a.saida)
    saida.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pm25-carga-") as t:
        srv = Servidor(Path(t), max(ns))
        resultados = []
        seq_global = 0
        try:
            srv.esperar()
            esperado = 0
            for n in ns:
                nos = list(srv.tokens)[:n]
                for modo in ("ritmo", "limite", "backlog"):
                    seq_global += 100000  # faixa de seq própria por cenário: nunca repete (boot_id, seq)
                    res, env = cenario(srv, nos, modo, a.duracao, a.intervalo, seq_global)
                    esperado += res["inseridas"]
                    # reenvio das últimas leituras de cada nó: deve ser idempotente
                    with httpx.Client(base_url=srv.base, timeout=60) as cli:
                        c2 = Contador()
                        for d in nos:
                            if env[d]:
                                enviar(cli, d, srv.tokens[d], env[d][-50:], c2)
                    res["reenvio"] = {"inseridas": c2.inseridas, "duplicadas": c2.duplicadas, "erros": c2.erros}
                    res["linhas_no_banco"] = contar(srv.db)
                    res["linhas_esperadas"] = esperado
                    res["perda_ou_excesso"] = res["linhas_no_banco"] - esperado
                    resultados.append(res)
                    print(json.dumps({k: res[k] for k in ("modo", "nos", "req_por_s", "http_201", "erros", "latencia",
                                                          "perda_ou_excesso")}, ensure_ascii=False), flush=True)
            conn = sqlite3.connect(srv.db)
            integridade = conn.execute("PRAGMA integrity_check").fetchone()[0]
            dup = conn.execute("SELECT COUNT(*) FROM (SELECT device_id,boot_id,seq FROM measurements GROUP BY 1,2,3 "
                               "HAVING COUNT(*)>1)").fetchone()[0]
            conn.close()
        finally:
            srv.parar()
            try:
                (saida / "uvicorn.log").write_text((Path(t) / "uvicorn.log").read_text(errors="replace")[-20000:], encoding="utf-8")
            except OSError:
                pass
        try:
            commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=SERVER_DIR, capture_output=True, text=True).stdout.strip()
        except Exception:
            commit = ""
        import fastapi
        import uvicorn
        ambiente = {"data_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "so": platform.platform(),
                    "cpu": platform.processor(), "nucleos": os.cpu_count(), "python": platform.python_version(),
                    "sqlite": sqlite3.sqlite_version, "fastapi": fastapi.__version__, "uvicorn": uvicorn.__version__,
                    "commit": commit, "workers_uvicorn": 1, "synchronous": "FULL", "journal_mode": "WAL",
                    "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
        out = {"ambiente": ambiente, "parametros": vars(a), "integridade_sqlite": integridade,
               "chaves_duplicadas": dup, "cenarios": resultados}
        (saida / "teste_carga_resultado.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
        print("integridade:", integridade, "| chaves duplicadas:", dup)
        print("gravado em", saida / "teste_carga_resultado.json")


if __name__ == "__main__":
    principal()
