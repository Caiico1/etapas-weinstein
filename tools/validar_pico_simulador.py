"""Validación con el simulador completo de la media exponencial de 14 días frente a la regla del pico (12-dic-2026).

`tools/validar_pico_gradual.py` midió solo el nivel de comisiones por unidad de liquidez: la media móvil
exponencial (EWMA) de vida media 14 días acertaba más que la regla actual (error 0,405 frente a 0,448) y
saltaba la mitad. Aquí se comprueba con el método de `simulador.calibrar` (escenarios con los datos de
antes de cada fecha frente a lo que pasó de verdad, en dólares): las mismas aperturas para cada regla.

Reglas: «actual» (nivel_efectivo de hoy), «ewma14» y «ewma21» (nivel = EWMA de las comisiones por unidad
de liquidez ÷ media del histórico, a cualquier plazo ≤ 90 días). La regla se cambia solo dentro de este
script (no toca el simulador).

Métricas por regla y plazo: cobertura P10–P90 del valor final; comisiones real ÷ simuladas (mediana por
pool y total); error por apertura = mediana de |log(real ÷ simulado)| de las comisiones con el factor
común recalibrado en el otro año (fuera de muestra), en todas las aperturas y en las de pico (r > 2).

    python tools/validar_pico_simulador.py [--procesos 4] [--salida out/validar_pico_simulador.json]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from etapas import simulador as S                      # noqa: E402
from etapas import simulador_aviso as A                # noqa: E402

REGLAS = ("actual", "ewma14", "ewma21")
PLAZOS = {7: 7, 30: 7}                                 # plazo → días entre aperturas
ULTIMOS = 730
ANCHO = 0.10
_ORIGINAL = S.History.nivel_efectivo


def _usar(regla: str) -> None:
    if regla == "actual":
        S.History.nivel_efectivo = _ORIGINAL
        return
    if regla.startswith("recorte"):                    # media exponencial de 14 d con los días recortados a k×
        k = float(regla.removeprefix("recorte"))

        def nivel_rec(self, dias=S.NIVEL_DIAS, plazo=30):
            if dias != S.NIVEL_DIAS or plazo > S.NIVEL_EWMA_PLAZO:
                return _ORIGINAL(self, dias, plazo)
            return {"factor": self.nivel_ewma(recorte=k), "ventana": regla, "pico": None}
        S.History.nivel_efectivo = nivel_rec
        return
    vida = float(regla.removeprefix("ewma"))

    def nivel_ewma(self, dias=S.NIVEL_DIAS, plazo=30):
        if dias != S.NIVEL_DIAS or plazo > 90:
            return _ORIGINAL(self, dias, plazo)
        y = np.nan_to_num(np.asarray(self.q0 + self.q1, float))
        if not len(y) or y.mean() <= 0:
            return {"factor": 1.0, "ventana": regla, "pico": None}
        a = 1 - 0.5 ** (1 / (vida * 24))
        e = pd.Series(y).ewm(alpha=a, adjust=True).mean().iloc[-1]   # sin recorte de días
        return {"factor": float(e / y.mean()), "ventana": regla, "pico": None}
    S.History.nivel_efectivo = nivel_ewma


def _r_por_fecha(key, chain) -> dict:
    """r = nivel 7 d ÷ nivel 90 d al abrir (00:00 de cada fecha)."""
    full = S.load(key, chain, historia=100_000)
    y = np.nan_to_num(np.asarray(full.q0 + full.q1, float))
    hrs = pd.to_datetime(full.df["hour"].iloc[:-1].to_numpy())
    c = np.concatenate([[0.0], np.cumsum(y)])
    out = {}
    for i in np.where(hrs.hour == 0)[0]:
        if i >= 90 * 24:
            n7, n90 = (c[i] - c[i - 168]) / 168, (c[i] - c[i - 2160]) / 2160
            out[str(hrs[i].date())] = n7 / n90 if n90 > 0 else 0.0
    return out


def _job(args):
    key, chain, dias, regla = args
    try:
        _usar(regla)
        r = S.calibrar(key, chain, dias, ANCHO, ultimos=ULTIMOS, paso=PLAZOS[dias])
        rs = _r_por_fecha(key, chain)
        det = [{**d, "pool": r["pool"], "red": r["red"], "dias": dias, "regla": regla,
                "r": rs.get(d["fecha"], np.nan)} for d in r["detalle"]]
        return det
    except Exception as e:                             # noqa: BLE001
        print(f"{key} {chain} {dias} d {regla}: {type(e).__name__}: {e}", file=sys.stderr)
        return []


def resumir(g: pd.DataFrame, factor_oos: pd.Series) -> dict:
    per_pool = g.groupby(["pool", "red"]).apply(
        lambda x: x["fees_real"].sum() / max(x["fees_p50"].sum(), 1e-9), include_groups=False)
    pct = g["pct"].to_numpy()
    ok = (g["fees_real"] > 0) & (g["fees_p50"] > 0)
    err = np.log(g.loc[ok, "fees_real"] / (g.loc[ok, "fees_p50"] * factor_oos[ok])).abs()
    pico = g.loc[ok, "r"] > 2
    return {"pruebas": len(g), "cobertura": float(np.mean((pct >= 0.1) & (pct <= 0.9))),
            "com_mediana_pool": float(per_pool.median()), "com_total": float(g["fees_real"].sum() / g["fees_p50"].sum()),
            "pools_0,8-1,2": float(np.mean((per_pool >= 0.8) & (per_pool <= 1.2))),
            "error_com": float(err.median()), "error_com_pico": float(err[pico].median()) if pico.any() else np.nan,
            "aperturas_pico": int(pico.sum()), "error_valor_usd": float((g["real"] - g["p50"]).abs().median())}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--procesos", type=int, default=4)
    ap.add_argument("--salida", default="out/validar_pico_simulador.json")
    ap.add_argument("--reglas", default=",".join(REGLAS), help="p. ej. actual,ewma14,recorte5,recorte7")
    a = ap.parse_args(argv)
    reglas = tuple(a.reglas.split(","))
    pools = A.reference_pools(S.HISTORIA_DIAS + ULTIMOS + max(PLAZOS) + 30)
    jobs = [(k, c, d, rg) for d in PLAZOS for rg in reglas for k, c in pools]
    print(f"{len(pools)} pools × {len(PLAZOS)} plazos × {len(reglas)} reglas = {len(jobs)} calibraciones", flush=True)
    t0 = time.time()
    with ProcessPoolExecutor(a.procesos) as ex:
        rows = pd.DataFrame([d for det in ex.map(_job, jobs) for d in det])
    n = rows.groupby(["pool", "red", "dias", "fecha"])["regla"].transform("nunique")
    rows = rows[n == len(reglas)].copy()
    corte = pd.Timestamp(rows["fecha"].max()) - pd.Timedelta(days=365)
    rows["año"] = np.where(pd.to_datetime(rows["fecha"]) <= corte, "año 1", "año 2")
    # factor común fuera de muestra: real ÷ simulado del OTRO año, por regla y plazo
    tot = rows.groupby(["regla", "dias", "año"]).apply(
        lambda x: x["fees_real"].sum() / x["fees_p50"].sum(), include_groups=False)
    otro = {"año 1": "año 2", "año 2": "año 1"}
    rows["factor_oos"] = [tot[(rg, d, otro[y])] for rg, d, y in zip(rows["regla"], rows["dias"], rows["año"])]
    out = {"pools": sorted({f"{p} {r}" for p, r in zip(rows["pool"], rows["red"])}),
           "fechas": [rows["fecha"].min(), rows["fecha"].max()], "segundos": round(time.time() - t0), "resultados": []}
    for (d, rg), g in rows.groupby(["dias", "regla"]):
        item = {"dias": int(d), "regla": rg, "todo": resumir(g, g["factor_oos"])}
        for y, gy in g.groupby("año"):
            item[y] = resumir(gy, gy["factor_oos"])
        out["resultados"].append(item)
    Path(a.salida).parent.mkdir(exist_ok=True)
    Path(a.salida).write_text(json.dumps(out, indent=1, ensure_ascii=False, default=float), encoding="utf-8")
    rows.to_csv(Path(a.salida).with_suffix(".csv"), index=False)
    print(f"\n{len(out['pools'])} pools, aperturas {out['fechas'][0]} → {out['fechas'][1]}, {out['segundos']} s")
    print(f"{'plazo':>5} {'regla':>7} {'pruebas':>7} {'P10–P90':>8} {'com.med':>8} {'com.tot':>8} {'pools ok':>8} "
          f"{'err com':>8} {'err pico':>8} {'n pico':>6} {'err $':>6}  {'año1 cob/err':>13} {'año2 cob/err':>13}")
    for it in out["resultados"]:
        t, y1, y2 = it["todo"], it.get("año 1", {}), it.get("año 2", {})
        print(f"{it['dias']:>5} {it['regla']:>7} {t['pruebas']:>7} {t['cobertura']:>8.1%} {t['com_mediana_pool']:>8.2f} "
              f"{t['com_total']:>8.2f} {t['pools_0,8-1,2']:>8.0%} {t['error_com']:>8.3f} {t['error_com_pico']:>8.3f} "
              f"{t['aperturas_pico']:>6} {t['error_valor_usd']:>6.0f}  "
              f"{y1.get('cobertura', 0):>6.0%}/{y1.get('error_com', 0):>5.3f} {y2.get('cobertura', 0):>6.0%}/{y2.get('error_com', 0):>5.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
