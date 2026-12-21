"""Copia de power4/rangos.py (repositorio power4, 21-dic-2026): rangos diario, semanal y mensual de Metapro (sección Rangos), deducidos de sus capturas desde el 16-nov-2026.

Sobre velas diarias cerradas de Binance, con el mismo cierre y la misma h en los tres marcos:
  - Volatilidad publicada v: cuántos de los últimos 30 rangos verdaderos (el de ayer incluido) son
    menores que el de ayer, dividido entre 30 (de 0 a 29/30).
  - h = (0,51 + 0,21 × v) × ATR de Wilder de 14 días. Distancia normal: h, 3 × h y 20/3 × h.
  - Si el nivel del marco queda más lejos que el borde normal, el borde pasa a él:
      diario    el pivote (extremo estricto de ±2 velas, confirmado con 2 detrás, de como mucho EDAD velas)
                MÁS CERCANO al precio y que siga en su lado; los que distan menos de JUNTOS se promedian;
      semanal   soporte: pivote bajo más extremo de 60 días; resistencia: 3.er máximo diario más alto de 25;
      mensual   soporte: como el semanal; resistencia: 6.º máximo diario más alto de 120.
  - Tope: ±8, ±22 y ±50 % del cierre. Medio = (soporte + resistencia) / 2.
Reglas de nivel del 19-dic-2026: cuadran los 106 rangos guardados en cada marco. Las anteriores (pivote más
reciente; máximo más extremo de 60 días) fallaban 4, 5 y 17. Cada captura nueva las pone a prueba.
"""
import pandas as pd

VENTANA_VOL, ALCANCE, EDAD, TOPE = 30, 2, 7, 0.08   # EDAD: fijada el 10-dic (con 8 o más, fallan BTC, ETH y SOL)
JUNTOS = 0.004          # dos casos: ETH 2-dic promedia niveles a 0,35 %; SOL 4-dic no los junta a 0,43 %
SEM_MULT, SEM_DIAS, SEM_TOPE, SEM_ALTO = 3, 60, 0.22, (25, 3)         # (días, puesto): (26, 4) cuadra igual
MES_MULT, MES_DIAS, MES_TOPE, MES_ALTO = 20 / 3, 60, 0.50, (120, 6)   # puesto 6 con 73 a 180 días


def _rango_verdadero(d: pd.DataFrame) -> pd.Series:
    prev = d["close"].shift(1)
    return pd.concat([d["high"] - d["low"], (d["high"] - prev).abs(), (d["low"] - prev).abs()], axis=1).max(axis=1)


def volatilidad(d: pd.DataFrame) -> float:
    """Volatilidad publicada: posición del último rango verdadero entre los de los últimos 30 días."""
    w = _rango_verdadero(d).tail(VENTANA_VOL)
    return int((w < w.iloc[-1]).sum()) / VENTANA_VOL


def _nivel_cercano(d: pd.DataFrame, bajo: bool) -> tuple[str, float] | None:
    """Pivote reciente más cercano al precio que sigue en su lado, con los casi iguales promediados."""
    c = float(d["close"].iloc[-1])
    p = sorted(((v, t) for t, v in _pivotes(d, bajo, EDAD) if (v < c if bajo else v > c)), key=lambda x: x[0])
    if not p:
        return None
    grupos = [[p[0]]]
    for v, t in p[1:]:
        if v / grupos[-1][0][0] - 1 <= JUNTOS:
            grupos[-1].append((v, t))
        else:
            grupos.append([(v, t)])
    g = grupos[-1 if bajo else 0]
    dias = " y ".join(t.strftime("%d-%m") for _, t in sorted(g, key=lambda x: x[1]))
    texto = ("mínimo" if bajo else "máximo") + " del " if len(g) == 1 else "media de " + ("mínimos" if bajo else "máximos") + " del "
    return texto + dias, sum(v for v, _ in g) / len(g)


def _alto(d: pd.DataFrame, dias: int, puesto: int) -> tuple[pd.Timestamp, float]:
    """El máximo diario que ocupa ese puesto, de mayor a menor, en los últimos `dias` días."""
    s = d["high"].tail(dias).sort_values(ascending=False)
    return s.index[puesto - 1], float(s.iloc[puesto - 1])


def _pivotes(d: pd.DataFrame, bajo: bool, edad: int) -> list[tuple[pd.Timestamp, float]]:
    """Pivotes de ±ALCANCE velas confirmados y de como mucho `edad` velas, del más reciente al más antiguo."""
    s = d["low" if bajo else "high"]
    n, out = len(d), []
    for i in range(n - 1 - ALCANCE, max(ALCANCE - 1, n - 2 - edad), -1):
        ventana, v = s.iloc[i - ALCANCE:i + ALCANCE + 1], s.iloc[i]
        if (ventana == v).sum() == 1 and v == (ventana.min() if bajo else ventana.max()):
            out.append((d.index[i], float(v)))
    return out


def _h(d: pd.DataFrame, v: float) -> float:
    return (0.51 + 0.21 * v) * float(_rango_verdadero(d).ewm(alpha=1 / 14, adjust=False).mean().iloc[-1])


def semanal(d: pd.DataFrame, vol: float | None = None) -> dict:
    """Rango semanal de Metapro (provisional) con las velas diarias cerradas `d`."""
    return _amplio(d, vol, SEM_MULT, SEM_DIAS, SEM_TOPE, SEM_ALTO)


def mensual(d: pd.DataFrame, vol: float | None = None) -> dict:
    """Rango mensual de Metapro (provisional) con las velas diarias cerradas `d`."""
    return _amplio(d, vol, MES_MULT, MES_DIAS, MES_TOPE, MES_ALTO)


def _amplio(d: pd.DataFrame, vol: float | None, mult: float, dias: int, tope: float, alto: tuple) -> dict:
    c = float(d["close"].iloc[-1])
    v = volatilidad(d) if vol is None else vol
    h = mult * _h(d, v)
    s, r, motivo_s, motivo_r = c - h, c + h, "volatilidad", "volatilidad"
    bajos = _pivotes(d, True, dias)
    pb = min(bajos, key=lambda x: x[1]) if bajos else None
    pa = _alto(d, *alto)
    if pb and pb[1] < s:
        s, motivo_s = pb[1], "mínimo del " + pb[0].strftime("%d-%m")
    if pa and pa[1] > r:
        r, motivo_r = pa[1], "máximo del " + pa[0].strftime("%d-%m")
    if s < c * (1 - tope):
        s, motivo_s = c * (1 - tope), f"tope −{round(100 * tope)} %"
    if r > c * (1 + tope):
        r, motivo_r = c * (1 + tope), f"tope +{round(100 * tope)} %"
    return {"vela": d.index[-1], "cierre": c, "vol": v, "soporte": s, "medio": (s + r) / 2, "resistencia": r,
            "motivo_soporte": motivo_s, "motivo_resistencia": motivo_r}


def diario(d: pd.DataFrame, vol: float | None = None) -> dict:
    """Rango diario de Metapro con las velas diarias cerradas `d` (la última es la de la etiqueta)."""
    c = float(d["close"].iloc[-1])
    v = volatilidad(d) if vol is None else vol
    atr = float(_rango_verdadero(d).ewm(alpha=1 / 14, adjust=False).mean().iloc[-1])
    h = (0.51 + 0.21 * v) * atr
    s, r, motivo_s, motivo_r = c - h, c + h, "volatilidad", "volatilidad"
    pb, pa = _nivel_cercano(d, True), _nivel_cercano(d, False)
    if pb and pb[1] < s:
        motivo_s, s = pb
    if pa and pa[1] > r:
        motivo_r, r = pa
    if s < c * (1 - TOPE):
        s, motivo_s = c * (1 - TOPE), "tope −8 %"
    if r > c * (1 + TOPE):
        r, motivo_r = c * (1 + TOPE), "tope +8 %"
    return {"vela": d.index[-1], "cierre": c, "vol": v, "soporte": s, "medio": (s + r) / 2, "resistencia": r,
            "motivo_soporte": motivo_s, "motivo_resistencia": motivo_r}


def por_marco(d: pd.DataFrame) -> dict:
    """Los tres rangos con las velas diarias cerradas `d`: {'1d': ..., '1w': ..., '1M': ...}.
    Vacío con menos de VENTANA_VOL + 14 velas."""
    if d is None or len(d) < VENTANA_VOL + 14:
        return {}
    x = d[["open", "high", "low", "close"]].astype(float).tail(400)
    v = volatilidad(x)
    return {"1d": diario(x, v), "1w": semanal(x, v), "1M": mensual(x, v)}


def etiqueta_vol(v: float) -> str:
    """«baja», «media» o «alta», con los umbrales vistos en Metapro (GUIA_RANGOS.md)."""
    return "baja" if v < 1 / 3 else "media" if v < 0.7 else "alta"
