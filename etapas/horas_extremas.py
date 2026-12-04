"""Horas con comisiones extremas: cuánto cobró de verdad un rango normal, leído de los eventos Swap.

    python -m etapas.horas_extremas            # comprueba las horas nuevas de los pools del ranking

El `fee_growth` de una hora suma las comisiones de todos los precios por los que pasó el pool. En un latigazo
(10-oct-2025: LINK/WETH llegó a -59 % y volvió en la misma hora) casi todo se cobra en ticks lejanos: un rango
de ±12 % cobró el 3 %. Pero no siempre: el 29-oct-2026 a las 22:00 un ±12 % cobró el 92 % en LINK/WETH y el
59 % en UNI/WETH. Por eso ni se dejan tal cual ni se borran por estar marcadas `suspect`.

Una posición en rango cobra, por unidad de liquidez, c/(1-c) × |Δ√P| en token1 (sube) o c/(1-c) × |Δ(1/√P)| en
token0 (baja), solo en el tramo del movimiento que cae dentro del rango. La suma sin recortar reproduce el
`fee_growth` de MetaProDB (×1,0000 en las 16 horas probadas el 1-dic-2026); la recortada a ±BANDA alrededor del
precio de inicio de la hora da la parte que cobra un rango normal. `backtest.load_hours` la aplica.

Solo v3, horas con más de MIN_PESO de las comisiones de la historia y pools sin comisiones concentradas (de los
pegados se ocupa `simulador.quitar_picos`). Con un rango más estrecho que BANDA aún se cuenta algo de más; con
uno más ancho, de menos. Todo local: out/horas_extremas.json.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

CACHE = Path(__file__).resolve().parent.parent / "out" / "horas_extremas.json"
BANDA = 0.20
MIN_PESO = 0.005
TOLERANCIA = 0.02                  # la suma de los Swap tiene que cuadrar con el fee_growth de MetaProDB
SWAP = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
RPC = {"ethereum": ("https://eth.drpc.org", "https://rpc.mevblocker.io"),
       "base": ("https://base.drpc.org", "https://mainnet.base.org"),
       "arbitrum": ("https://arbitrum.drpc.org", "https://arb1.arbitrum.io/rpc")}
TRAMO = {"ethereum": 100, "base": 300, "arbitrum": 2000}


def _logs(chain: str, address: str, desde: int, hasta: int) -> list[dict]:
    out, x = [], desde
    while x <= hasta:
        y = min(x + TRAMO[chain] - 1, hasta)
        err: Exception = OSError("sin respuesta")
        for k in range(8):
            url = RPC[chain][k % len(RPC[chain])]
            try:
                body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_getLogs", "params": [
                    {"address": address, "topics": [SWAP], "fromBlock": hex(x), "toBlock": hex(y)}]}).encode()
                req = urllib.request.Request(url, body, {"Content-Type": "application/json", "User-Agent": "etapas/0.1"})
                with urllib.request.urlopen(req, timeout=40) as r:
                    d = json.loads(r.read())
                if "error" in d:
                    raise OSError(str(d["error"])[:100])
                out += d["result"]
                break
            except (OSError, ValueError) as e:
                err = e
                time.sleep(1.5)
        else:
            raise OSError(f"eth_getLogs: {err}")
        x = y + 1
    return out


def crecimiento(sp: np.ndarray, fee: float, lo: float = 1e-40, hi: float = 1e40) -> tuple[float, float]:
    """Comisiones (token0, token1) por unidad de liquidez de un rango [lo, hi] en √P, con el camino `sp`."""
    c = np.clip(np.asarray(sp, float), lo, hi)
    d, di = np.diff(c), np.diff(1 / c)
    k = fee / (1 - fee)
    return float(k * di[di > 0].sum()), float(k * d[d > 0].sum())


def partes(sp: np.ndarray, fee: float, g0: float, g1: float, u0: float, u1: float,
           banda: float = BANDA) -> dict | None:
    """Parte de g0 y g1 que cobró ±banda; None si los Swap no reproducen el fee_growth (no se corrige).
    `u0`, `u1`: dólares por unidad mínima de cada token."""
    t0, t1 = crecimiento(sp, fee)
    total = g0 * u0 + g1 * u1
    if total <= 0:
        return None
    cuadra = (t0 * u0 + t1 * u1) / total
    if abs(cuadra - 1) > TOLERANCIA:
        return None
    q = float(np.sqrt(1 + banda))
    r0, r1 = crecimiento(sp, fee, sp[0] / q, sp[0] * q)
    return {"r0": min(1.0, r0 / t0) if t0 > 0 else 1.0, "r1": min(1.0, r1 / t1) if t1 > 0 else 1.0, "cuadra": cuadra}


def leer(path: Path | None = None) -> dict:
    try:
        return json.loads((path or CACHE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def aplicar(pool: dict, df, datos: dict | None = None):
    """Recorta fee_growth0/1 de las horas comprobadas. Sin caché no cambia nada."""
    horas = (leer() if datos is None else datos).get(f"{pool['chain']}|{pool['pool_id']}", {})
    horas = {h: x for h, x in horas.items() if "r0" in x}
    if not horas:
        return df
    clave = df["hour"].dt.strftime("%Y-%m-%d %H:00")
    for n in ("0", "1"):
        df[f"fee_growth{n}"] = df[f"fee_growth{n}"] * clave.map({h: x["r" + n] for h, x in horas.items()}).fillna(1.0)
    return df


def actualizar(pools: list[dict] | None = None, logs=_logs, path: Path | None = None, progreso=None) -> dict:
    """Comprueba las horas extremas que falten y guarda la caché tras cada pool."""
    from . import backtest as B
    from . import ranking
    from . import simulador as S
    path = path or CACHE
    datos = leer(path)
    pools = [p for p in (ranking.candidatos() if pools is None else pools) if p["version"] == "v3"]
    res = {"nuevas": 0, "sin_cuadrar": 0, "errores": 0}
    for i, p in enumerate(pools):
        try:
            h = S.load(p["pool_id"], p["chain"])
        except B.BacktestError:
            continue
        if h.picos_quitados or h.concentracion() > S.MAX_CONCENTRACION or h.dias_historia < ranking.MIN_HIST:
            continue
        y = np.nan_to_num(h.q0 + h.q1)
        if y.sum() <= 0:
            continue
        hechas = datos.setdefault(f"{p['chain']}|{p['pool_id']}", {})
        con = B._connect()
        try:
            for j in np.flatnonzero(y > MIN_PESO * y.sum()):
                hora = h.df["hour"].iloc[j]
                k = hora.strftime("%Y-%m-%d %H:00")
                if k in hechas:
                    continue
                r = con.execute("""
                    SELECT v.block, (SELECT min(block) FROM pool_hour x WHERE x.chain = v.chain
                                     AND x.pool_id = v.pool_id AND x.hour > v.hour),
                           v.fee_growth0, v.fee_growth1, v.usd0, v.usd1, v.protocol_share
                    FROM pool_hour_v v WHERE v.chain = ? AND v.pool_id = ? AND v.hour = ?""",
                                [p["chain"], p["pool_id"], hora.to_pydatetime()]).fetchone()
                try:
                    ev = logs(p["chain"], p["pool_id"], r[0] + 1, r[1])
                except (OSError, TypeError):
                    res["errores"] += 1                          # se reintenta la próxima vez
                    continue
                sp = np.array([float(h.df["sqrt_price"].iloc[j])]
                              + [int(x["data"][2:][128:192], 16) / 2 ** 96 for x in ev])
                lp = 1 - (r[6] or 0)                             # el fee_growth ya va sin la parte del protocolo
                x = partes(sp, h.pool["fee"] / 1e6, (r[2] or 0) / lp, (r[3] or 0) / lp,
                           r[4] / 10 ** h.pool["dec0"], r[5] / 10 ** h.pool["dec1"])
                hechas[k] = x or {"sin_cuadrar": True}
                res["nuevas"] += 1
                res["sin_cuadrar"] += x is None
        finally:
            con.close()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(datos, indent=1), encoding="utf-8")
        tmp.replace(path)
        if progreso:
            progreso(i + 1, len(pools))
    return res


def main() -> int:
    r = actualizar(progreso=lambda i, n: print(f"\r{i}/{n}", end="", file=sys.stderr))
    print(f"\n{r['nuevas']} horas comprobadas, {r['sin_cuadrar']} sin cuadrar (no se corrigen), {r['errores']} con error")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
