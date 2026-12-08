"""¿Acierta el simulador con poco histórico? Prueba de la fase 2 de Solana (8-dic-2026).

Solana solo tiene datos en MetaProDB desde el 8-dic-2026. Para decidir si sus pools pueden entrar en el
ranking y en Power4 con 90 días de datos («histórico corto») o hay que esperar a 180, se mide con pools
EVM (con años de datos) cuánto acierta el simulador si solo hubiera visto 90, 180, 365 o 730 días.

Las mismas fechas de apertura para todos los históricos (cada 7 días durante los dos últimos años; a 90
días de plazo, cada 14), los pools de referencia del aviso mensual con datos suficientes para 730 días,
rango ±10 %, 5.000 $ y 400 escenarios: el método de simulador.calibrar. Criterio fijado antes de medir:
con 90 días, P10–P90 recoge el 70–90 % de los resultados reales y comisiones reales ÷ simuladas ×0,80–1,20,
en los dos años.

    python tools/validar_historia_corta.py [--procesos 4] [--salida out/validar_historia_corta.json]

Resultado (8-dic-2026; 12 pools, aperturas sep-2024 → nov-2026; P10–P90 / comisiones real ÷ sim. mediana):
    plazo   90 días          180 días         365 días         730 días (actual)
    7 d     80,4 % / 0,90    81,0 % / 0,92    79,7 % / 0,94    81,3 % / 0,94     años: 79/82 % con 90 d
    30 d    77,1 % / 0,95    78,3 % / 0,99    78,6 % / 1,00    78,2 % / 1,01     años: 86/67 % con 90 d (730: 84/71)
    90 d    82,7 % / 0,94    85,2 % / 0,99    86,6 % / 1,02    86,6 % / 1,03     comisiones año 2: 0,73 (730: 0,81)
Con 90 días acierta casi igual que con 730 (1–4 puntos menos, horquilla algo más ancha). A 7 días (el plazo
del sello de Power4) cumple el criterio los dos años; a 30 días el año 2 queda en 67 %, por debajo de la banda,
como el propio histórico de 730 días (71 %). Límite: son pools EVM grandes y asentados; un pool de Solana
puede comportarse distinto en sus primeros meses.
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

HISTORIAS = (90, 180, 365, 730)
PLAZOS = {7: 7, 30: 7, 90: 14}                         # plazo → días entre aperturas
ULTIMOS = 730                                          # aperturas de los dos últimos años
ANCHO = 0.10
BANDA_COB, BANDA_COM = (0.70, 0.90), (0.80, 1.20)


def _job(args):
    key, chain, dias, historia = args
    try:
        r = S.calibrar(key, chain, dias, ANCHO, historia, ultimos=ULTIMOS, paso=PLAZOS[dias])
        r["detalle"] = [{**d, "pool": r["pool"], "red": r["red"]} for d in r["detalle"]]
        return (key, chain, dias, historia, r)
    except Exception as e:                             # noqa: BLE001
        print(f"{key} {chain} {dias} d / {historia} d: {type(e).__name__}: {e}", file=sys.stderr)
        return (key, chain, dias, historia, None)


def resumir(rows: pd.DataFrame) -> dict:
    """Cobertura P10–P90, colas, comisiones (mediana entre pools de real ÷ simulado y total) y error."""
    per_pool = rows.groupby(["pool", "red"]).apply(
        lambda g: g["fees_real"].sum() / max(g["fees_p50"].sum(), 1e-9), include_groups=False)
    pct = rows["pct"].to_numpy()
    return {"pruebas": len(rows),
            "cobertura": float(np.mean((pct >= 0.1) & (pct <= 0.9))),
            "bajo_p10": float(np.mean(pct < 0.1)), "sobre_p90": float(np.mean(pct > 0.9)),
            "comisiones_mediana": float(per_pool.median()),
            "comisiones_pools_en_banda": float(np.mean((per_pool >= BANDA_COM[0]) & (per_pool <= BANDA_COM[1]))),
            "comisiones_total": float(rows["fees_real"].sum() / rows["fees_p50"].sum()),
            "error_mediana_usd": float((rows["real"] - rows["p50"]).abs().median()),
            "anchura_p10_p90_usd": float((rows["p90"] - rows["p10"]).median()),
            "en_rango_real": float(rows["rango_real"].mean()), "en_rango_sim": float(rows["rango_p50"].mean())}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--procesos", type=int, default=4)
    ap.add_argument("--salida", default="out/validar_historia_corta.json")
    a = ap.parse_args(argv)
    pools = A.reference_pools(max(HISTORIAS) + ULTIMOS + max(PLAZOS) + 30)
    jobs = [(k, c, d, h) for d in PLAZOS for h in HISTORIAS for k, c in pools]
    print(f"{len(pools)} pools × {len(PLAZOS)} plazos × {len(HISTORIAS)} históricos = {len(jobs)} calibraciones", flush=True)
    t0 = time.time()
    with ProcessPoolExecutor(a.procesos) as ex:
        res = list(ex.map(_job, jobs))
    rows = pd.DataFrame([{**d, "dias": dd, "historia": h} for _, _, dd, h, r in res if r for d in r["detalle"]])
    # mismas aperturas en todos los históricos: solo (pool, plazo, fecha) presentes en los cuatro
    n = rows.groupby(["pool", "red", "dias", "fecha"])["historia"].transform("nunique")
    rows = rows[n == len(HISTORIAS)].copy()
    corte = pd.Timestamp(rows["fecha"].max()) - pd.Timedelta(days=365)
    rows["año"] = np.where(pd.to_datetime(rows["fecha"]) <= corte, "año 1", "año 2")
    out = {"pools": [f"{r['pool']} {r['red']}" for _, _, _, _, r in res[:len(pools)] if r],
           "fechas": [rows["fecha"].min(), rows["fecha"].max()], "segundos": round(time.time() - t0),
           "resultados": []}
    for (d, h), g in rows.groupby(["dias", "historia"]):
        item = {"dias": int(d), "historia": int(h), "todo": resumir(g)}
        for y, gy in g.groupby("año"):
            item[y] = resumir(gy)
        out["resultados"].append(item)
    Path(a.salida).parent.mkdir(exist_ok=True)
    Path(a.salida).write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    rows.to_csv(Path(a.salida).with_suffix(".csv"), index=False)
    print(f"\n{len(out['pools'])} pools, aperturas {out['fechas'][0]} → {out['fechas'][1]}, {out['segundos']} s")
    print(f"{'plazo':>5} {'hist.':>5} {'pruebas':>7}  {'P10–P90':>7} {'<P10':>5} {'>P90':>5}  {'com.med':>7} "
          f"{'pools ok':>8}  {'año1 cob/com':>13} {'año2 cob/com':>13}  {'error $':>7} {'ancho $':>7}")
    for it in out["resultados"]:
        t, y1, y2 = it["todo"], it.get("año 1", {}), it.get("año 2", {})
        print(f"{it['dias']:>5} {it['historia']:>5} {t['pruebas']:>7}  {t['cobertura']:>7.1%} {t['bajo_p10']:>5.0%} "
              f"{t['sobre_p90']:>5.0%}  {t['comisiones_mediana']:>7.2f} {t['comisiones_pools_en_banda']:>8.0%}  "
              f"{y1.get('cobertura', 0):>6.0%}/{y1.get('comisiones_mediana', 0):>5.2f} "
              f"{y2.get('cobertura', 0):>6.0%}/{y2.get('comisiones_mediana', 0):>5.2f}  "
              f"{t['error_mediana_usd']:>7.0f} {t['anchura_p10_p90_usd']:>7.0f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
