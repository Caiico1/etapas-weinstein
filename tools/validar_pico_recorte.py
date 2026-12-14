"""¿Mejora recortar los días de pico antes de la media exponencial? Estudio del 14-dic-2026.

El simulador usa como nivel de comisiones (plazo ≤ 30 días) la media móvil exponencial de vida media 14
días (EWMA14) de las comisiones por unidad de liquidez. Un pico de pocos días la arrastra durante semanas:
cbBTC/WETH 0,3 % de Base, 14-dic-2026, tras 172.000 $ de comisiones en 3–5-dic (un día normal ~5.000 $),
EWMA14 = 1,27 veces la media del histórico frente a 0,39 la última semana y 0,64 a 90 días.

Variantes: EWMA14 sobre las comisiones con cada día recortado a k veces la mediana de los 30 días
anteriores (solo pasado: sin mirar adelante), k = 2, 3, 5; y la mediana de EWMA14, 30 d y 90 d.
Método y métricas: los de tools/validar_pico_gradual.py (previsión de los 7 días siguientes, error
fuera de muestra con el sesgo del otro año), más «tras un pico»: aperturas con algún día de los 14
anteriores por encima de 5 veces la mediana de su mes.

    python tools/validar_pico_recorte.py [--salida out/validar_pico_recorte.json]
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
KS = (2, 3, 4, 5, 7, 10)


def _ewma(y: np.ndarray, half_days: float = 14) -> np.ndarray:
    a = 1 - 0.5 ** (1 / (half_days * H))
    return pd.Series(y).ewm(alpha=a, adjust=True).mean().to_numpy()


def recortar(y: np.ndarray, k: float, dias_ref: int = 30) -> tuple[np.ndarray, np.ndarray]:
    """Cada bloque de 24 h (contado desde el final) recortado a k × mediana de los `dias_ref` bloques
    anteriores; las horas del día se escalan en proporción. Devuelve (y recortado, día con pico)."""
    n = len(y) // H
    off = len(y) - n * H
    d = y[off:].reshape(n, H).sum(axis=1)
    med = pd.Series(d).rolling(dias_ref, min_periods=7).median().shift(1).to_numpy()
    cap = np.where(np.isfinite(med) & (med > 0), k * med, np.inf)
    f = np.where(d > cap, cap / np.where(d > 0, d, 1), 1.0)
    out = y.copy()
    out[off:] = (y[off:].reshape(n, H) * f[:, None]).ravel()
    pico = np.zeros(len(y), bool)
    pico[off:] = np.repeat(d > np.where(np.isfinite(med) & (med > 0), 5 * med, np.inf), H)
    return out, pico


def pool_rows(p: dict) -> pd.DataFrame | None:
    h = S.load(p["pool_id"], p["chain"], 1200)
    y = np.nan_to_num(np.asarray(h.q0 + h.q1, float))
    hrs = pd.to_datetime(h.df["hour"].iloc[:-1].to_numpy())
    if len(y) < (90 + 30) * H:
        return None
    c = np.concatenate([[0.0], np.cumsum(y)])
    mean = lambda a, b: (c[b] - c[a]) / (b - a)
    idx = [i for i in range(90 * H, len(y) - PLAZO_H) if hrs[i].hour == 0]
    if not idx:
        return None
    t = np.array(idx)
    ew = _ewma(y)
    v = {"ACTUAL EWMA14": ew[t - 1]}
    _, pico = recortar(y, 5)
    for k in KS:
        yk, _ = recortar(y, k)
        v[f"EWMA14 recorte {k}×"] = _ewma(yk)[t - 1]
    n30, n90 = mean(t - 30 * H, t), mean(t - 90 * H, t)
    v["mediana(EWMA14,30,90)"] = np.median(np.stack([ew[t - 1], n30, n90]), axis=0)
    cp = np.concatenate([[0], np.cumsum(pico)])
    tras = (cp[t] - cp[t - 14 * H]) > 0
    r = np.where(n90 > 0, mean(t - 7 * H, t) / n90, 0.0)
    return pd.DataFrame({"pool": p["label"], "red": p["chain"], "fecha": hrs[t], "real": mean(t, t + PLAZO_H),
                         "r": r, "tras_pico": tras, **v})


def resumir(df: pd.DataFrame, nombres: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    df = df[(df["real"] > 0) & (df[nombres] > 0).all(axis=1)].copy()
    df["anyo"] = np.where(df["fecha"] < df["fecha"].min() + (df["fecha"].max() - df["fecha"].min()) / 2, 1, 2)
    out = []
    for n in nombres:
        e = np.log(df["real"] / df[n])
        sesgo = {a: float(np.median(e[df["anyo"] == a])) for a in (1, 2)}
        oos = e - df["anyo"].map({1: sesgo[2], 2: sesgo[1]})
        tp, pico = df["tras_pico"], df["r"] > 2
        f = df.sort_values(["pool", "red", "fecha"])
        salto = np.log(f[n]).groupby([f["pool"], f["red"]]).diff().abs().dropna()
        out.append({"variante": n, "sesgo real÷prev.": float(np.exp(np.median(e))),
                    "error": float(np.median(oos.abs())), "error P90": float(np.quantile(oos.abs(), 0.9)),
                    "error año1": float(np.median(oos[df["anyo"] == 1].abs())),
                    "error año2": float(np.median(oos[df["anyo"] == 2].abs())),
                    "error tras pico": float(np.median(oos[tp].abs())),
                    "sesgo tras pico": float(np.exp(np.median(e[tp]))),
                    "error r>2": float(np.median(oos[pico].abs())),
                    "salto P95": float(np.quantile(salto, 0.95))})
    return pd.DataFrame(out), df


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--salida", default="out/validar_pico_recorte.json")
    a = ap.parse_args()
    partes = []
    for p in [p for p in R.candidatos() if p["chain"] != "solana"]:
        try:
            d = pool_rows(p)
            if d is not None:
                partes.append(d)
        except Exception as e:                         # noqa: BLE001
            print(f"{p['label']} {p['chain']}: {type(e).__name__}: {e}", file=sys.stderr)
    todo = pd.concat(partes, ignore_index=True)
    nombres = [c for c in todo.columns if c not in ("pool", "red", "fecha", "real", "r", "tras_pico")]
    res, usado = resumir(todo, nombres)
    print(f"{usado.groupby(['pool', 'red']).ngroups} pools · {len(usado)} aperturas diarias · "
          f"{usado['fecha'].min():%Y-%m-%d} → {usado['fecha'].max():%Y-%m-%d} · tras pico: {usado['tras_pico'].sum()}"
          f" · r>2: {(usado['r'] > 2).sum()}\n")
    pd.set_option("display.width", 250)
    print(res.round(3).to_string(index=False))
    Path(a.salida).parent.mkdir(parents=True, exist_ok=True)
    Path(a.salida).write_text(json.dumps(res.to_dict("records"), indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
