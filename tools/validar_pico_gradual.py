"""¿Mejora una regla del pico gradual al salto actual? Estudio del 12-dic-2026.

La regla actual (`simulador.nivel_efectivo`, 8-dic-2026): si la última semana cobró más de PICO_RATIO (2)
veces el nivel de 90 días, a ≤ 14 días de plazo se usa el nivel de 30 días; si no, el de 90. Es un salto:
un solo desplome que entra o sale de la ventana de 7 días casi duplica la previsión de un día para otro
(WBTC/WETH 0,3 %, 11→12-dic-2026: 41,8 $ → 23,3 $ de comisiones a 7 días con 5.000 $).

Método (directo, sin escenarios): en el simulador las comisiones de los escenarios son el histórico
reescalado al nivel elegido, así que la previsión de comisiones por unidad de liquidez de los próximos 7
días es la media de la ventana que se elija (los factores comunes AJUSTE_COMISIONES y factor_plazo son
iguales para todas las variantes). Para cada pool candidato del ranking y cada día a las 00:00 con 90 días
de histórico detrás: real = media de las comisiones por unidad de liquidez de las 168 h siguientes;
previsión = la de cada variante con lo visto hasta ese momento. Error = log(real ÷ previsión).

  - sesgo: mediana de real ÷ previsión (lo corrige el factor común; se informa, no puntúa).
  - error: mediana de |error − sesgo|, con el sesgo medido en el otro año (fuera de muestra).
  - en pico (r = n7/n90 > 2) y en la frontera (1,5 < r < 3): el mismo error en esos subconjuntos.
  - estabilidad: saltos de la previsión de un día al siguiente (P95 de |Δlog| y % de días con > 30 %).

    python tools/validar_pico_gradual.py [--salida out/validar_pico_gradual.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from etapas import ranking as R                        # noqa: E402
from etapas import simulador as S                      # noqa: E402

H = 24
PLAZO_H = 7 * H


def _blend(n90, n30, w):
    return n90 ** (1 - w) * n30 ** w                   # media geométrica ponderada


def variantes(n7, n30, n90, ew14, ew21, ew30):
    r = np.where(n90 > 0, n7 / n90, 0.0)
    v = {
        "90 d (sin regla)": n90,
        "30 d siempre": n30,
        "7 d (anualizar)": n7,
        "ACTUAL salto en r>2": np.where(r > 2, n30, n90),
        "rampa r 1→2": _blend(n90, n30, np.clip(r - 1, 0, 1)),
        "rampa r 1→3": _blend(n90, n30, np.clip((r - 1) / 2, 0, 1)),
        "rampa r 1,5→3": _blend(n90, n30, np.clip((r - 1.5) / 1.5, 0, 1)),
        "rampa log r 1→4": _blend(n90, n30, np.clip(np.log(np.maximum(r, 1e-9)) / np.log(4), 0, 1)),
        "mediana(7,30,90)": np.median(np.stack([n7, n30, n90]), axis=0),
        "media geom. 30·90": np.sqrt(n30 * n90),
        "EWMA vida media 14 d": ew14,
        "EWMA vida media 21 d": ew21,
        "EWMA vida media 30 d": ew30,
    }
    return v, r


def _ewma(y: np.ndarray, half_days: float) -> np.ndarray:
    a = 1 - 0.5 ** (1 / (half_days * H))
    return pd.Series(y).ewm(alpha=a, adjust=True).mean().to_numpy()


def pool_rows(p: dict) -> pd.DataFrame | None:
    h = S.load(p["pool_id"], p["chain"], 1200)
    y = np.nan_to_num(np.asarray(h.q0 + h.q1, float))
    hrs = pd.to_datetime(h.df["hour"].iloc[:-1].to_numpy())
    if len(y) < (90 + 30) * H:
        return None
    c = np.concatenate([[0.0], np.cumsum(y)])
    mean = lambda a, b: (c[b] - c[a]) / (b - a)
    ew = {d: _ewma(y, d) for d in (14, 21, 30)}
    idx = [i for i in range(90 * H, len(y) - PLAZO_H) if hrs[i].hour == 0]
    if not idx:
        return None
    t = np.array(idx)
    n7, n30, n90 = mean(t - 7 * H, t), mean(t - 30 * H, t), mean(t - 90 * H, t)
    real = mean(t, t + PLAZO_H)
    v, r = variantes(n7, n30, n90, ew[14][t - 1], ew[21][t - 1], ew[30][t - 1])
    df = pd.DataFrame({"pool": p["label"], "red": p["chain"], "fecha": hrs[t], "real": real, "r": r, **v})
    return df


def resumir(df: pd.DataFrame, nombres: list[str]) -> pd.DataFrame:
    df = df[(df["real"] > 0) & (df[nombres] > 0).all(axis=1)].copy()
    df["anyo"] = np.where(df["fecha"] < df["fecha"].min() + (df["fecha"].max() - df["fecha"].min()) / 2, 1, 2)
    out = []
    for n in nombres:
        e = np.log(df["real"] / df[n])
        sesgo = {a: float(np.median(e[df["anyo"] == a])) for a in (1, 2)}
        oos = e - df["anyo"].map({1: sesgo[2], 2: sesgo[1]})   # sesgo del otro año
        pico, fr = df["r"] > 2, (df["r"] > 1.5) & (df["r"] < 3)
        f = df.sort_values(["pool", "red", "fecha"])
        salto = np.log(f[n]).groupby([f["pool"], f["red"]]).diff().abs().dropna()
        out.append({"variante": n, "sesgo real÷prev.": float(np.exp(np.median(e))),
                    "error": float(np.median(oos.abs())), "error P90": float(np.quantile(oos.abs(), 0.9)),
                    "error año1": float(np.median(oos[df["anyo"] == 1].abs())),
                    "error año2": float(np.median(oos[df["anyo"] == 2].abs())),
                    "error pico": float(np.median(oos[pico].abs())), "sesgo pico": float(np.exp(np.median(e[pico]))),
                    "error frontera": float(np.median(oos[fr].abs())),
                    "salto P95": float(np.quantile(salto, 0.95)), "días >30 %": float((salto > np.log(1.3)).mean())})
    return pd.DataFrame(out), df


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--salida", default="out/validar_pico_gradual.json")
    a = ap.parse_args()
    pools = [p for p in R.candidatos() if p["chain"] != "solana"]
    partes = []
    for p in pools:
        try:
            d = pool_rows(p)
            if d is not None:
                partes.append(d)
        except Exception as e:                         # noqa: BLE001
            print(f"{p['label']} {p['chain']}: {type(e).__name__}: {e}", file=sys.stderr)
    todo = pd.concat(partes, ignore_index=True)
    nombres = [c for c in todo.columns if c not in ("pool", "red", "fecha", "real", "r")]
    res, usado = resumir(todo, nombres)
    print(f"{usado.groupby(['pool', 'red']).ngroups} pools · {len(usado)} aperturas diarias · "
          f"{usado['fecha'].min():%Y-%m-%d} → {usado['fecha'].max():%Y-%m-%d} · en pico (r>2): {(usado['r'] > 2).sum()}\n")
    pd.set_option("display.width", 250)
    print(res.round(3).to_string(index=False))
    Path(a.salida).parent.mkdir(parents=True, exist_ok=True)
    Path(a.salida).write_text(json.dumps(res.to_dict("records"), indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
