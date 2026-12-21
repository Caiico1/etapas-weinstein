"""Etapa Power4 según el manual de Power 4 (MetaPro Academy), para compararla con la de Weinstein.

Mismo motor que el repositorio power4 (power4/manual.py), decidido con Javier el 2-dic-2026 a partir
del «Manual Operativo: Estrategia de Mapeo de Etapas y Triggers de Cambio de Estado».

Ciclo sin saltos: 4 → 1 → 2 → 3 → 4. Las únicas vueltas atrás son las cancelaciones (1 → 4 si la
base falla y 3 → 2 si el techo falla). Nunca 3 → 1, 1 → 3, 2 → 4 ni 4 → 2.

  - SMA20 «verde» si sube frente a la vela anterior y «roja» si baja. La SMA40 y el cruce de medias
    son consecuencia, nunca condición.
  - Máximo relevante: supera los máximos de las 3 velas de cada lado (sin empates); mínimo, igual con
    los mínimos, mecha incluida. Se conoce 3 velas después; la vela en curso (mensual) no confirma.
  - Disparadores, solo a cierre: 4 → 1 sobre el último máximo relevante; 1 → 2 sobre la resistencia
    del rango de la 1, con SMA20 verde y un mínimo relevante creciente; 2 → 3 bajo el último mínimo
    relevante; 3 → 4 bajo el soporte del rango de la 3, con SMA20 roja.
  - Salida por medias (7-dic-2026, «B»): 1 → 4 y 2 → 3 también con 3 cierres seguidos bajo la SMA20
    o un cierre bajo la SMA20 y la SMA40 con la SMA20 sin subir. Con 20 monedas de Binance mejoró
    el diario en 19 de 20 y el mensual en 12 de 19; en semanal, empate. El 1 → 4 por medias es una
    cancelación (el disparador para volver a 1 parte del techo de la base fallida).
  - Rango de la 1: resistencia = último máximo relevante formado dentro de la etapa (si no hay, el
    máximo desde que empezó); soporte = mínimo absoluto de la etapa 4 anterior. Rango de la 3:
    soporte = último mínimo relevante formado dentro (si no hay, el mínimo desde que empezó);
    resistencia = máximo absoluto de la etapa 2 anterior.
  - Cancelaciones: 1 → 4 al cerrar bajo el soporte de la 1; 3 → 2 al cerrar sobre la resistencia de
    la 3. El disparador siguiente parte de la frontera opuesta del rango fallido y pasa al siguiente
    pivote que se forme. El disparador es siempre el último pivote vigente.
  - Arranque: 2 con los dos últimos máximos y mínimos relevantes crecientes y SMA20 verde; 4 con los
    dos decrecientes y SMA20 roja. Hasta entonces, 0 («Rango»).
  - Calidad como filtro: una E2 o E4 está «validada» si cierra al lado correcto de la SMA20 en el 95 %
    de sus velas, con predominio de velas de su color y pivotes en orden. Sin validar («débil»), no cuenta para
    el semáforo de largo plazo (con pocos pivotes, AAVE mensual seguía en E2 con el precio un 76 % abajo).
  - Semáforos: largo plazo (mensual + semanal), alcista con los dos en E2 validada y bajista con los dos
    en E4 validada; swing (semanal + diario), alcista con los dos en E2 y bajista con los dos en E4,
    validadas o no (3-dic-2026). Si no, quieto. El marco de 6 h no forma pareja y no se calcula.
Como MetaPro, el mensual cuenta el mes en curso hasta el último cierre diario (LIVE).

Historia: hasta el 2-dic-2026 las reglas reproducían las capturas de MetaPro (3 cierres al otro lado
de la SMA20, SMA20 frente a hace 5 velas, pivotes por marco); ese día se probó el método literal y
por la tarde se pasó al manual. Las validaciones de octubre del README se hicieron con las reglas
antiguas.
"""
import math

import numpy as np
import pandas as pd

from . import indicators as ind

FAST, SLOW = 20, 40
CLOSES = 3           # cierres seguidos bajo la SMA20 que sacan de la 1 o de la 2 (salida por medias)
PIVOT_K = 3          # velas a cada lado de un pivote, en todos los marcos
VALID_PCT = 0.95     # calidad: parte de las velas de la etapa al lado correcto de la SMA20
LIVE = {"1M"}        # marcos en que MetaPro cuenta la vela en curso
NAMES = {0: "Rango", 1: "Acumulación", 2: "Avance", 3: "Distribución", 4: "Declive"}
ALLOWED = {(4, 1), (1, 2), (2, 3), (3, 4), (1, 4), (3, 2)}    # ciclo + cancelaciones
PAIRS = {"largo": ("1M", "1w"), "swing": ("1w", "1d")}
# Semáforos que exigen etapas validadas: el largo plazo sí; el swing no (3-dic-2026: sin el filtro duró
# 24 días de mediana frente a 7 y su ventaja sobre «quieto» se sostuvo en 2017-22 y en 2022-26).
VALIDITY_FILTER = {"largo": True, "swing": False}
PAIR_NAMES = {"largo": "Largo plazo", "swing": "Swing"}
TF_NAMES = {"1M": "mensual", "1w": "semanal", "1d": "diario"}


def relevant(df: pd.DataFrame, k: int = PIVOT_K, live: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """Máximos y mínimos relevantes estrictos; con `live`, la última vela no confirma ninguno."""
    d = df.iloc[:-1] if live else df
    high, low = d["high"], d["low"]
    rh, rl = high[::-1].shift(1).rolling(k).max()[::-1], low[::-1].shift(1).rolling(k).min()[::-1]
    is_ph = ((high > high.shift(1).rolling(k).max()) & (high > rh)).fillna(False).to_numpy()
    is_pl = ((low < low.shift(1).rolling(k).min()) & (low < rl)).fillna(False).to_numpy()
    if live:
        is_ph, is_pl = np.append(is_ph, False), np.append(is_pl, False)
    return is_ph, is_pl


def classify(df: pd.DataFrame, live: bool = False, k: int = PIVOT_K) -> pd.DataFrame:
    """Etapa de cada vela («p4»), el motivo del cambio («how») y los niveles que la cambiarían."""
    hi, lo, c = df["high"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy()
    s20 = ind.sma(df["close"], FAST)
    d20 = s20.diff().to_numpy()
    f20, f40 = s20.to_numpy(), ind.sma(df["close"], SLOW).to_numpy()
    is_ph, is_pl = relevant(df, k, live)
    n = len(df)
    stage = np.zeros(n, dtype=int)
    how = np.full(n, "", dtype=object)
    up, down = np.full(n, np.nan), np.full(n, np.nan)
    maxs: list[tuple[int, float]] = []
    mins: list[tuple[int, float]] = []
    cur, start = 0, 0
    sup1 = res3 = np.nan
    fix4 = fix2 = None                      # (vela, nivel) de partida tras una cancelación
    below = 0                               # cierres seguidos bajo la SMA20

    def last(lst, since=None):
        vals = [v for i, v in lst if since is None or i >= since]
        return vals[-1] if vals else np.nan

    def current_level(lst, fix):
        if fix is not None and not any(i >= fix[0] for i, _ in lst):
            return fix[1]
        return last(lst)

    for t in range(n):
        p = t - k - 1                       # pivote confirmado al cierre de la vela anterior
        if p >= 0:
            if is_ph[p]:
                maxs.append((p, hi[p]))
            if is_pl[p]:
                mins.append((p, lo[p]))
        if not np.isnan(f20[t]):
            below = below + 1 if c[t] < f20[t] else 0
        if np.isnan(d20[t]):
            continue
        green, red = d20[t] > 0, d20[t] < 0
        ma_down = below >= CLOSES or (not np.isnan(f40[t]) and c[t] < f20[t] and c[t] < f40[t]
                                      and d20[t] <= 0)
        prev, why = cur, ""
        if cur == 0:
            if len(maxs) > 1 and len(mins) > 1:
                if maxs[-1][1] > maxs[-2][1] and mins[-1][1] > mins[-2][1] and green:
                    cur, why = 2, "arranque"
                elif maxs[-1][1] < maxs[-2][1] and mins[-1][1] < mins[-2][1] and red:
                    cur, why = 4, "arranque"
        elif cur == 4:
            lvl = current_level(maxs, fix4)
            up[t] = lvl
            if c[t] > lvl:
                cur, why = 1, "max"
                sup1 = lo[start:t + 1].min()
        elif cur == 1:
            res = last(maxs, start)
            if np.isnan(res):
                res = hi[start:t].max()
            up[t], down[t] = res, sup1
            rising = len(mins) > 1 and mins[-1][1] > mins[-2][1]
            if c[t] < sup1 or ma_down:
                cur, why = 4, "cancela" if c[t] < sup1 else "medias"
                fix4 = (t, res)
            elif c[t] > res and green and rising:
                cur, why = 2, "rango"
        elif cur == 2:
            lvl = current_level(mins, fix2)
            down[t] = lvl
            if c[t] < lvl or ma_down:
                cur, why = 3, "min" if c[t] < lvl else "medias"
                res3 = hi[start:t + 1].max()
        elif cur == 3:
            sup = last(mins, start)
            if np.isnan(sup):
                sup = lo[start:t].min()
            up[t], down[t] = res3, sup
            if c[t] > res3:
                cur, why = 2, "cancela"
                fix2 = (t, sup)
            elif c[t] < sup and red:
                cur, why = 4, "rango"
        if cur != prev:
            start = t
            if why != "cancela" and not (cur == 4 and why == "medias"):
                fix4 = fix2 = None
        stage[t], how[t] = cur, why
    return pd.DataFrame({"p4": stage, "how": how, "close": c, "sma20": s20, "sma20_diff": d20,
                         "up": up, "down": down}, index=df.index)


def _start(st: np.ndarray) -> int:
    t = len(st) - 1
    while t > 0 and st[t - 1] == st[t]:
        t -= 1
    return t


def quality(df: pd.DataFrame, hist: pd.DataFrame, live: bool = False, k: int = PIVOT_K) -> dict:
    """Cómo encaja la etapa actual con su descripción del manual (no cambia la etapa)."""
    st = hist["p4"].to_numpy()
    t0, cur = _start(st), int(st[-1])
    seg, h = df.iloc[t0:], hist.iloc[t0:]
    n = len(seg)
    above = float((seg["close"] > h["sma20"]).mean())
    green = float((seg["close"] > seg["open"]).mean())
    crosses = int((np.sign(seg["close"] - h["sma20"]).diff().fillna(0) != 0).sum())
    out = {"velas": n, "cruces": crosses, "valid": None, "fallos": []}
    if cur in (2, 4):
        is_ph, is_pl = relevant(df, k, live)
        mark = (is_pl if cur == 2 else is_ph)[t0:] & (np.arange(n) < n - k)
        pts = (seg["low"] if cur == 2 else seg["high"]).to_numpy()[mark]
        order = len(pts) < 2 or bool(np.all(np.diff(pts) > 0) if cur == 2 else np.all(np.diff(pts) < 0))
        side = above if cur == 2 else 1 - above
        color = green if cur == 2 else 1 - green
        out["fallos"] = [txt for txt, ok in (
            (f"cierre {'sobre' if cur == 2 else 'bajo'} la SMA20 el {_pct(side)} de las velas "
             f"(pide {_pct(VALID_PCT)})", side >= VALID_PCT),
            (f"velas {'verdes' if cur == 2 else 'rojas'} el {_pct(color)} (pide más del 50 %)", color > 0.5),
            ("mínimos relevantes no crecientes (pide crecientes)" if cur == 2
             else "máximos relevantes no decrecientes (pide decrecientes)", order))
            if not ok]
        out["corto"] = [txt for txt, ok in (
            (f"{_pct(side)} {'sobre' if cur == 2 else 'bajo'} SMA20 (pide {_pct(VALID_PCT)})", side >= VALID_PCT),
            (f"{_pct(color)} {'verdes' if cur == 2 else 'rojas'} (pide más del 50 %)", color > 0.5),
            ("mínimos no crecientes (pide crecientes)" if cur == 2
             else "máximos no decrecientes (pide decrecientes)", order)) if not ok]
        out["valid"] = not out["fallos"]
    return out


def _pct(x: float) -> str:
    return f"{100 * x:.0f} %"


DEST = {"up": {4: 1, 1: 2, 3: 2}, "down": {2: 3, 3: 4, 1: 4}}   # etapa a la que lleva cada nivel


def nearest_change(stage: int | None, close: float | None, up: float | None,
                   down: float | None) -> tuple[int, float] | None:
    """(etapa destino, movimiento desde el último cierre) del nivel de cambio más cercano."""
    levels = {"up": up, "down": down}
    op = [(DEST[k][stage], lv / close - 1) for k, lv in levels.items()
          if stage in DEST[k] and lv is not None and close]
    return min(op, key=lambda x: abs(x[1])) if op else None


def change_text(stage: int | None, close: float | None, up: float | None, down: float | None) -> str:
    """«a E3: −1.1%»: cuánto tendría que moverse el precio hasta el nivel de cambio más cercano."""
    nc = nearest_change(stage, close, up, down)
    return f"a E{nc[0]}: {nc[1]:+.1%}".replace("-", "−") if nc else ""


def weak(stage: int | None, valid: bool | None) -> bool:
    """E2 o E4 sin validar: se muestra como «débil»."""
    return stage in (2, 4) and valid is False


def stage_name(stage: int, valid: bool | None = None) -> str:
    """«Avance», o «Avance débil» si la E2 está sin validar."""
    return NAMES[stage] + (" débil" if weak(stage, valid) else "")


def weak_detail(stage: int | None, valid: bool | None, fails: list[str] | None = None) -> str:
    """Qué falla de una etapa débil frente a su umbral: «64 % sobre SMA20 (pide 95 %) · 27 % verdes
    (pide más del 50 %)»; «» si no es débil."""
    return " · ".join(fails or []) if weak(stage, valid) else ""


def _p(x: float | None) -> str:
    if x is None:
        return "—"
    return f"{x:,.0f}" if abs(x) >= 1000 else f"{x:,.2f}" if abs(x) >= 1 else f"{x:.4g}"


ENTRY = {"max": "cerró sobre el último máximo relevante", "min": "cerró bajo el último mínimo relevante",
         "rango": "rompió a cierre el rango de la etapa anterior", "cancela": "se canceló la etapa anterior",
         "arranque": "por la estructura de máximos y mínimos al inicio de la serie",
         "medias": "perdió las medias (3 cierres seguidos bajo la SMA20, o cierre bajo la SMA20 y la SMA40 "
                   "con la SMA20 sin subir)"}
MA_EXIT = "; también con 3 cierres seguidos bajo la SMA20 o un cierre bajo la SMA20 y la SMA40 con la SMA20 sin subir"


def reason(stage: int, since: pd.Timestamp, how: str, up: float, down: float, q: dict) -> str:
    """Por qué está en la etapa, qué la cambiaría y si está validada."""
    if stage == 0:
        return "Sin etapa todavía: falta una estructura clara de máximos y mínimos relevantes."
    parts = [f"En {stage} desde la vela del {since:%Y-%m-%d}: {ENTRY.get(how, '')}."]
    if stage == 4:
        parts.append(f"Pasa a 1 con un cierre sobre el último máximo relevante ({_p(up)}).")
    elif stage == 1:
        parts.append(f"Pasa a 2 con un cierre sobre la resistencia del rango ({_p(up)}), la SMA20 al alza y un "
                     f"mínimo relevante creciente; un cierre bajo el soporte ({_p(down)}) cancela la base y "
                     f"vuelve a 4{MA_EXIT}.")
    elif stage == 2:
        parts.append(f"Pasa a 3 con un cierre bajo el último mínimo relevante ({_p(down)}){MA_EXIT}.")
    else:
        parts.append(f"Pasa a 4 con un cierre bajo el soporte del rango ({_p(down)}) y la SMA20 a la baja; un "
                     f"cierre sobre la resistencia ({_p(up)}) cancela el techo y vuelve a 2.")
    if stage in (2, 4):
        parts.append("Validada." if q["valid"] else
                     "Débil (sin validar): " + ", ".join(q["fallos"]) + ". No cuenta para el semáforo de largo plazo.")
    else:
        parts.append(f"Ha cruzado la SMA20 {q['cruces']} {'vez' if q['cruces'] == 1 else 'veces'} "
                     f"en {q['velas']} velas.")
    return " ".join(parts)


def evaluate(df: pd.DataFrame, current: pd.Series | None = None) -> dict | None:
    """Etapa de la última vela cerrada (o de la vela en curso si se pasa `current`, marcos de LIVE):
    {'stage', 'valid', 'reason', 'up', 'down'}; None con menos de FAST + 1 velas."""
    live = current is not None
    if live:
        df = pd.concat([df, current.to_frame().T.astype(float)])
    if len(df) <= FAST:
        return None
    hist = classify(df, live)
    row, t0 = hist.iloc[-1], _start(hist["p4"].to_numpy())
    st = int(row["p4"])
    q = quality(df, hist, live) if st else {"valid": None, "fallos": [], "velas": 0, "cruces": 0}
    up = None if np.isnan(row["up"]) else float(row["up"])
    down = None if np.isnan(row["down"]) else float(row["down"])
    seg = df.iloc[t0:]
    return {"stage": st, "valid": q["valid"], "fails": q.get("corto", []), "up": up, "down": down,
            "close": float(df["close"].iloc[-1]),
            # para las barras de rango: desde cuándo está en la etapa, sus extremos y la última vela
            "since": f"{hist.index[t0]:%Y-%m-%d}", "low": float(seg["low"].min()),
            "high": float(seg["high"].max()), "date": f"{df.index[-1]:%Y-%m-%d}",
            "reason": reason(st, hist.index[t0], hist["how"].iloc[t0], up, down, q)}


def latest(df: pd.DataFrame, pivot_k: int = PIVOT_K,
           current: pd.Series | None = None) -> tuple[int | None, str]:
    """(etapa, motivo) como `evaluate`; (None, '') con pocas velas. `pivot_k` se ignora (siempre 3)."""
    ev = evaluate(df, current)
    return (None, "") if ev is None else (ev["stage"], ev["reason"])


def alignment(upper: int | None, lower: int | None, valid: tuple = (True, True)) -> str:
    """«alcista» (2 + 2), «bajista» (4 + 4) o «quieto»; una etapa sin validar no alinea."""
    if all(valid) and upper == lower == 2:
        return "alcista"
    if all(valid) and upper == lower == 4:
        return "bajista"
    return "quieto"


def lights(stages: dict) -> dict:
    """Semáforo de cada pareja a partir de {marco: (etapa, validada)}: {pareja: (luz, motivo)}."""
    out = {}
    for name, (a, b) in PAIRS.items():
        if stages.get(a, (None,))[0] is None or stages.get(b, (None,))[0] is None:
            continue
        (sa, va), (sb, vb) = stages[a], stages[b]
        light = alignment(sa, sb, (bool(va), bool(vb)) if VALIDITY_FILTER[name] else (True, True))
        txt = lambda tf, s, v: f"{TF_NAMES[tf]} en {s}" + (" débil" if s in (2, 4) and not v else "")
        out[name] = (light, f"{txt(a, sa, va)} y {txt(b, sb, vb)}")
    return out


def jumps(hist: pd.DataFrame) -> list[tuple]:
    """Cambios de etapa no permitidos (debe salir vacío)."""
    e = hist["p4"].to_numpy()
    return [(hist.index[t], int(e[t - 1]), int(e[t])) for t in range(1, len(e))
            if e[t] != e[t - 1] and e[t - 1] != 0 and (int(e[t - 1]), int(e[t])) not in ALLOWED]


def divergence(stage: int | None, p4: int | None, close: float | None = None,
               invalid: float | None = None, valid: bool | None = None) -> str | None:
    """Aviso cuando Power4 va contra la tendencia de Weinstein: Weinstein en 2 y Power4 en 3 o 4,
    o Weinstein en 4 y Power4 en 1 o 2. Power4, con medias más cortas, suele girar antes; es el
    momento de revisar, no una señal de cambio (Power4 no predijo mejor en la validación).
    Una E2 o E4 de Power4 sin validar (`valid` False) no avisa: no cuenta, como en los semáforos."""
    if p4 in (2, 4) and valid is False:
        return None
    if stage == 2 and p4 in (3, 4):
        word, cross, trend = "Alcista", "bajo", "bajista"
    elif stage == 4 and p4 in (1, 2):
        word, cross, trend = "Bajista", "sobre", "alcista"
    else:
        return None
    seen = (f"Power4 ya ve tendencia {trend}" if p4 in (2, 4)
            else f"Power4 ya da por terminada la etapa {stage}")
    text = f"Discrepancia: Weinstein en {stage} ({word}) y Power4 en {p4} ({NAMES[p4]}): {seen}."
    if invalid is not None and close:
        text += (f" La etapa {stage} de Weinstein se invalida con un cierre {cross} {_p(invalid)} "
                 f"(a {abs(invalid / close - 1):.1%} del cierre).")
    return text


# ---------------------------------------------------------------- salida de pools (Power4)
# Regla de cierre de un pool frente a un estable, adoptada el 9-dic-2026 tras validarla con MetaProDB
# (9 pools v3 de ETH y BTC contra USDC, ±30 %, 1.568 aperturas de 180 días desde 2022). Se decide en la
# vela SEMANAL cerrada en que el activo pasa a E3 o E4 por primera vez después de abrir (un cambio de
# etapa, no la etapa con la que se abrió): si en ese momento el IL de la posición (sin comisiones) es
# peor que IL_EXIT, cerrar a USDC; si no, mantener y no volver a mirar la etapa en esa posición.
#   No tocar nunca:            mediana +10,2 %, media +2,4 %, peor 10 % −28,9 %
#   Salir siempre en E3/E4:    mediana  +2,4 %, media +1,3 %, peor 10 % −16,1 %
#   Salir solo si IL < −5 %:   mediana  +9,4 %, media +3,2 %, peor 10 % −19,3 % (sale en el 23 %)
# Con IL grande, esperar a que «volviera» fue lo peor (peor 10 % −44 %): el precio siguió cayendo en E4.
# Vigilar el IL en las semanas siguientes a la señal salió peor (mediana +7,6 %, media +1,7 %). El umbral
# sale de esos mismos datos (−2 % también funciona): no es una prueba fuera de muestra.
EXIT_STAGES = (3, 4)
IL_EXIT = -0.05
EXIT_SOURCE = "Power4: cambio a E3 o E4 en semanal con IL peor que −5 %"
SALIR, MANTENER, REVISAR, SIN_DATOS = "SALIR", "MANTENER", "REVISAR", "sin datos"


def _week_close(t: pd.Timestamp) -> pd.Timestamp:
    return t + pd.Timedelta(days=7)


def il_lp(p0: float, p: float, low: float, high: float) -> float:
    """IL de una posición de liquidez concentrada (sin comisiones) frente a mantener lo depositado:
    valor de la posición / valor de los tokens del depósito − 1, con precios en estable por activo."""
    def amounts(x):
        x = min(max(x, low), high)
        return 1 / math.sqrt(x) - 1 / math.sqrt(high), math.sqrt(x) - math.sqrt(low)
    b0, q0 = amounts(p0)
    b, q = amounts(p)
    hodl = b0 * p + q0
    return (b * p + q) / hodl - 1 if hodl > 0 else 0.0


def _price_es(x: float) -> str:
    t = f"{x:,.2f}" if x >= 1000 else f"{x:.6g}"
    return t.replace(",", "§").replace(".", ",").replace("§", ".")


def _pct_es(x: float) -> str:
    return f"{x * 100:+.1f} %".replace(".", ",").replace("-", "−")


def exit_signal(weekly: pd.DataFrame | None, opened: pd.Timestamp | None = None,
                low: float | None = None, high: float | None = None,
                entry: float | None = None) -> tuple[str, str]:
    """Salida de Power4 para un pool abierto frente a un estable, con las velas SEMANALES CERRADAS del
    activo: (acción, explicación). Busca la primera vela cerrada después de abrir que pasa a E3 o E4 y
    mide el IL con su cierre, el rango (low–high) y el precio de entrada (si falta, el cierre semanal de
    la apertura). Sin fecha de apertura, solo decide si la última vela es la del cambio. REVISAR cuando
    hay señal pero faltan datos para medir el IL."""
    if weekly is None or len(weekly) <= SLOW:
        return SIN_DATOS, "sin velas semanales suficientes para la etapa de Power4"
    st = classify(weekly)["p4"].astype(int)
    idx = pd.DatetimeIndex(st.index)
    closes = pd.DatetimeIndex([_week_close(t) for t in (idx.tz_localize(None) if idx.tz else idx)])
    px = weekly["close"].astype(float).to_numpy()
    last = int(st.iloc[-1])
    since = closes[_start(st.to_numpy())]
    when = lambda t: t.strftime("%d-%m-%Y")
    if opened is not None:
        opened = pd.Timestamp(opened)
        opened = opened.tz_localize(None) if opened.tzinfo else opened
        before = [k for k, c in enumerate(closes) if c <= opened]
        p = int(st.iloc[before[-1]]) if before else None
        if entry is None and before:
            entry = float(px[before[-1]])
        hit = None
        for k in range(len(st)):
            if closes[k] <= opened:
                continue
            s = int(st.iloc[k])
            if s in EXIT_STAGES and s != p:
                hit = k
                break
            p = s
    else:
        hit = len(st) - 1 if last in EXIT_STAGES and last != int(st.iloc[-2]) else None
        if hit is None:
            if last in EXIT_STAGES:
                return MANTENER, (f"semanal en E{last} ({NAMES[last].lower()}) desde el {when(since)}: la "
                                  f"salida se decide en la vela del cambio; indica la fecha de apertura para "
                                  f"saber si fue después de abrir")
            return MANTENER, (f"semanal en E{last} ({NAMES[last].lower()}) desde el {when(since)}. La salida "
                              f"se decide si una vela semanal cierra con cambio a E3 o E4 (cierre a USDC si el "
                              f"IL es peor que −5 %)")
    if hit is None:
        return MANTENER, (f"semanal en E{last} ({NAMES[last].lower()}) desde el {when(since)}, sin cambio a E3 "
                          f"o E4 desde que abriste. La salida se decide si una vela semanal cierra con ese "
                          f"cambio (cierre a USDC si el IL es peor que −5 %)")
    s, c, pc = int(st.iloc[hit]), closes[hit], float(px[hit])
    head = f"el semanal pasó a E{s} ({NAMES[s].lower()}) en la vela que cerró el {when(c)}"
    if low is None or high is None or entry is None:
        return REVISAR, (f"{head}. Para decidir falta el IL: indica el rango y el precio de entrada (o la "
                         f"fecha de apertura). Regla: cerrar a USDC si el IL en esa vela es peor que −5 %")
    il = il_lp(entry, pc, low, high)
    if il < IL_EXIT:
        return SALIR, (f"{head} con un IL de {_pct_es(il)} (cierre {_price_es(pc)}, entrada {_price_es(entry)}), peor que "
                       f"el −5 % ({EXIT_SOURCE}). Cierra el pool a USDC; no reabras hasta que la entrada "
                       f"vuelva a darlo")
    return MANTENER, (f"{head}, pero con un IL de solo {_pct_es(il)} (cierre {_price_es(pc)}, entrada {_price_es(entry)}): "
                      f"no se sale. Con el IL pequeño, quedarse rindió más en el histórico; la etapa ya no "
                      f"vuelve a decidir la salida de esta posición")


def parse_entry(text: str) -> float | None:
    """Precio de entrada en una nota libre: «entrada 2650» o «entrada 2.650,5»."""
    import re
    m = re.search(r"entrada\s*:?\s*([\d.,]+\d)", text or "", re.I)
    if not m:
        return None
    x = m.group(1)
    if "," in x and "." in x:      # 2.650,5 o 2,650.5
        x = x.replace(".", "").replace(",", ".") if x.rfind(",") > x.rfind(".") else x.replace(",", "")
    elif "," in x:
        x = x.replace(",", ".")
    try:
        return float(x)
    except ValueError:
        return None


def parse_opened(text: str) -> pd.Timestamp | None:
    """Fecha de apertura en una nota libre: 2026-12-10, 10-12-2026 o 10/12/2026."""
    import re
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text or "")
    if m:
        y, mo, d = m.groups()
    else:
        m = re.search(r"\b(\d{1,2})[-/](\d{1,2})[-/](\d{4})\b", text or "")
        if not m:
            return None
        d, mo, y = m.groups()
    try:
        return pd.Timestamp(int(y), int(mo), int(d))
    except ValueError:
        return None
