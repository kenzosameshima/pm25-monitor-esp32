"""Gráficos de concordância entre os nós (dispersão e Bland-Altman), a partir de com_horas_suspeitas/concordancia_nos_pares.csv.

Script avulso, fora do git (resultados/ não é versionada). Estilo de scripts/result_figures.py.
Regressão, viés e limites usam só as horas sem hora suspeita (as 248 h da análise principal);
as horas com hora suspeita aparecem em cinza.

Uso: ..\\.venv-figuras\\Scripts\\python.exe figuras_concordancia.py
"""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

HERE = Path(__file__).parent
INK, MUTED, GRID = "#1f2933", "#6b7785", "#d9dee4"
BLUE, ORANGE = "#2a6fb0", "#c9601a"
UNIT = "PM2,5 (µg/m³)"


def style(ax):
    ax.grid(color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(MUTED)
    ax.tick_params(colors=MUTED, labelsize=9)


def fmt(v, d=1):
    return f"{v:.{d}f}".replace(".", ",")


df = pd.read_csv(HERE / "com_horas_suspeitas" / "concordancia_nos_pares.csv")
sus = df["suspeita_a"] | df["suspeita_b"]
ok, bad = df[~sus], df[sus]
x, y = ok["pm25_b"].to_numpy(float), ok["pm25_a"].to_numpy(float)
assert len(ok) == 248 and len(bad) == 32, (len(ok), len(bad))

out = HERE / "figuras"
out.mkdir(exist_ok=True)

# ---- dispersão: no-01 em função do no-02
top = float(max(df["pm25_a"].max(), df["pm25_b"].max())) * 1.05
slope, intercept = np.polyfit(x, y, 1)
fig, ax = plt.subplots(figsize=(5.2, 5.2))
ax.scatter(bad["pm25_b"], bad["pm25_a"], s=14, color=MUTED, alpha=0.5, linewidths=0, label=f"com hora suspeita ({len(bad)} h)")
ax.scatter(x, y, s=14, color=BLUE, alpha=0.45, linewidths=0, label=f"sem hora suspeita ({len(ok)} h)")
ax.plot([0, top], [0, top], color=MUTED, linewidth=1, linestyle="--", label="1:1")
ax.plot([0, top], [intercept, intercept + slope * top], color=ORANGE, linewidth=2,
        label=f"regressão: y = {fmt(slope, 2)}x + {fmt(intercept)}")
ax.set_xlim(0, top)
ax.set_ylim(0, top)
ax.set_aspect("equal")
ax.set_xlabel("no-02, " + UNIT, color=INK, fontsize=10)
ax.set_ylabel("no-01, " + UNIT, color=INK, fontsize=10)
style(ax)
ax.legend(frameon=False, fontsize=8, loc="upper left")
ax.set_title("Médias horárias: no-01 × no-02, lado a lado", color=INK, fontsize=11, loc="left")
fig.savefig(out / "dispersao_nos.png", dpi=200, bbox_inches="tight", facecolor="white")
plt.close(fig)

# ---- Bland-Altman: diferença (no-01 - no-02) pela média dos dois
def ba(d):
    return (d["pm25_a"] + d["pm25_b"]) / 2, d["pm25_a"] - d["pm25_b"]

mean_ok, diff_ok = ba(ok)
mean_bad, diff_bad = ba(bad)
bias, sd = diff_ok.mean(), diff_ok.std(ddof=1)
lo, hi = bias - 1.96 * sd, bias + 1.96 * sd
fig, ax = plt.subplots(figsize=(6.4, 4.2))
ax.scatter(mean_bad, diff_bad, s=14, color=MUTED, alpha=0.5, linewidths=0, label=f"com hora suspeita ({len(bad)} h)")
ax.scatter(mean_ok, diff_ok, s=14, color=BLUE, alpha=0.45, linewidths=0, label=f"sem hora suspeita ({len(ok)} h)")
ax.axhline(bias, color=ORANGE, linewidth=2, label=f"viés: {fmt(bias, 2)}")
for v, name in ((lo, "inferior"), (hi, "superior")):
    ax.axhline(v, color=MUTED, linewidth=1, linestyle="--")
    ax.text(ax.get_xlim()[1], v, f" {fmt(v, 2)}", color=MUTED, fontsize=8, va="center")
ax.set_xlabel("Média dos dois nós, " + UNIT, color=INK, fontsize=10)
ax.set_ylabel("no-01 − no-02, µg/m³", color=INK, fontsize=10)
style(ax)
ax.legend(frameon=False, fontsize=8, loc="lower right")
ax.set_title("Bland-Altman: no-01 − no-02 (limites de 95%)", color=INK, fontsize=11, loc="left")
fig.savefig(out / "bland_altman_nos.png", dpi=200, bbox_inches="tight", facecolor="white")
plt.close(fig)

print(f"regressão y = {slope:.3f}x + {intercept:.2f}; viés {bias:.2f}; sd {sd:.3f}; limites {lo:.2f} a {hi:.2f}")
