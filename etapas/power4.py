"""Etapa según el método Power4 (MetaPro Academy, sobre el ciclo de 4 etapas de Weinstein), con las
reglas estrictas que fijó Javier el 2-dic-2026, para compararla con la etapa de Weinstein.

1. Medias: SMA20 y SMA40, pendiente de una vela a otra.
   - 2 (Avance): las dos medias suben y la SMA20 está sobre la SMA40.
   - 4 (Declive): las dos medias bajan y la SMA20 está bajo la SMA40.
   - 1 y 3: transición; la SMA20 se aplana y el precio la cruza arriba y abajo.
2. Máximo relevante: vela cuyo máximo supera los máximos de las 3 velas de su izquierda y de las 3
   de su derecha (estricto). Mínimo relevante: igual con los mínimos, mecha incluida. Ventana de 3
   en todos los marcos; se conoce 3 velas después.
3. Validación (informativa, no cambia la etapa): en 2, mínimos relevantes estrictamente crecientes,
   cierre sobre la SMA20 el 95 % de las velas de la etapa y más velas verdes que rojas; en 4, lo
   simétrico. En 1 y 3, cuántas veces cruza el precio la SMA20.
4. Cambio de etapa solo por cierre (nunca por mecha):
   - De 2 a 3: la vela que cierra bajo el último mínimo relevante.
   - De 4 a 1: la vela que cierra sobre el último máximo relevante.
   - Salvaguarda del paso 1: estando en 2, pasa a 3 si cierra bajo las dos medias con la SMA20 sin
     subir, o si las medias cumplen las condiciones de 4, aunque no haya perdido el mínimo (nunca de
     2 a 4 directamente); lo simétrico de 4 a 1. Sin ella, AAVE mensual seguía en 2 con el precio de
     315 a 97: sus mínimos relevantes eran mechas (79,5 y 57,8) que ningún cierre perdía.
   - Desde 1, la primera vela con las medias de 2 entra en 2; para volver a 4 hace falta, además de
     las medias de 4, cerrar bajo el último mínimo relevante (así unas medias casi planas no
     devuelven la base a 4 a las dos velas). Simétrico desde 3: a 4 con las medias de 4, y a 2 con
     las medias de 2 y un cierre sobre el último máximo relevante.
   - Antes de la primera señal, «Rango» (0).
Con menos de 40 velas no hay SMA40: «Posible E4/E2 (incipiente)» según la pendiente de la SMA20.
Como MetaPro, en el mensual cuenta el mes en curso hasta el último cierre diario (LIVE).

Antes del 2-dic-2026 las reglas estaban ajustadas para reproducir las capturas de MetaPro (3 cierres
seguidos al otro lado de la SMA20, mínimo de la vela que abrió la etapa 1, ventana de pivote por
marco); con las estrictas puede discrepar de MetaPro en algunos marcos.
"""
import numpy as np
import pandas as pd

from . import indicators as ind

FAST, SLOW = 20, 40
PIVOT_K = 3         # velas a cada lado de un máximo o mínimo relevante, en todos los marcos
VALID_PCT = 0.95    # parte de las velas de la etapa al lado correcto de la SMA20 para validarla
LIVE = {"1M"}       # marcos en que MetaPro cuenta la vela en curso
NAMES = {0: "Rango", 1: "Acumulación", 2: "Avance", 3: "Distribución", 4: "Declive"}


def relevant(df: pd.DataFrame, k: int = PIVOT_K) -> tuple[pd.Series, pd.Series]:
    """Máximos y mínimos relevantes: extremo estricto frente a las k velas de cada lado."""
    high, low = df["high"], df["low"]
    left_h, right_h = high.shift(1).rolling(k).max(), high[::-1].shift(1).rolling(k).max()[::-1]
    left_l, right_l = low.shift(1).rolling(k).min(), low[::-1].shift(1).rolling(k).min()[::-1]
    return ((high > left_h) & (high > right_h)).fillna(False),         ((low < left_l) & (low < right_l)).fillna(False)


def _last_confirmed(flags: pd.Series, values: pd.Series, k: int) -> np.ndarray:
    """Para cada vela, el último pivote ya confirmado antes de ella (formado k velas antes o más)."""
    lvl = values.where(flags).ffill()
    return lvl.shift(k + 1).to_numpy()


def classify(df: pd.DataFrame, pivot_k: int = PIVOT_K) -> pd.DataFrame:
    """Etapa Power4 de cada vela, con las medias y el último máximo y mínimo relevante vigentes."""
    close = df["close"]
    s20, s40 = ind.sma(close, FAST), ind.sma(close, SLOW)
    is_ph, is_pl = relevant(df, pivot_k)
    # Pivote vigente antes de la vela: un pivote en c se confirma al cerrar c + k
    ph = _last_confirmed(is_ph, df["high"], pivot_k)
    pl = _last_confirmed(is_pl, df["low"], pivot_k)
    c, f, s = close.to_numpy(), s20.to_numpy(), s40.to_numpy()
    df_, ds = s20.diff().to_numpy(), s40.diff().to_numpy()
    n = len(df)
    stage = np.zeros(n, dtype=int)
    how = np.full(n, "", dtype=object)
    cur = 0
    for t in range(n):
        if np.isnan(ds[t]):
            continue
        bull = df_[t] > 0 and ds[t] > 0 and f[t] > s[t]
        bear = df_[t] < 0 and ds[t] < 0 and f[t] < s[t]
        under, over = c[t] < f[t] and c[t] < s[t], c[t] > f[t] and c[t] > s[t]
        prev, why = cur, ""
        if cur == 2:
            if not np.isnan(pl[t]) and c[t] < pl[t]:
                cur, why = 3, "min"
            elif bear or (under and df_[t] <= 0):
                cur, why = 3, "medias"
        elif cur == 4:
            if not np.isnan(ph[t]) and c[t] > ph[t]:
                cur, why = 1, "max"
            elif bull or (over and df_[t] >= 0):
                cur, why = 1, "medias"
        elif cur == 1:
            if bull:
                cur, why = 2, "avance"
            elif bear and (np.isnan(pl[t]) or c[t] < pl[t]):
                cur, why = 4, "declive"
        elif cur == 3:
            if bear:
                cur, why = 4, "declive"
            elif bull and (np.isnan(ph[t]) or c[t] > ph[t]):
                cur, why = 2, "avance"
        elif bull:
            cur, why = 2, "avance"
        elif bear:
            cur, why = 4, "declive"
        stage[t], how[t] = cur, (why if cur != prev else "")
    return pd.DataFrame({"p4": stage, "sma20": s20, "sma40": s40, "sma20_diff": s20.diff(),
                         "sma40_diff": s40.diff(), "ph": ph, "pl": pl, "how": how,
                         "is_ph": is_ph.to_numpy(), "is_pl": is_pl.to_numpy()}, index=df.index)


def _start(st: np.ndarray) -> int:
    """Primera vela de la etapa actual."""
    t = len(st) - 1
    while t > 0 and st[t - 1] == st[t]:
        t -= 1
    return t


def validate(df: pd.DataFrame, hist: pd.DataFrame, k: int = PIVOT_K) -> tuple[bool | None, str]:
    """Paso 3: ¿la estructura de la etapa actual cumple sus parámetros? (None en 0, 1 y 3)."""
    st = hist["p4"].to_numpy()
    t0, cur = _start(st), int(st[-1])
    seg, h = df.iloc[t0:], hist.iloc[t0:]
    n = len(seg)
    side = (seg["close"] > h["sma20"]) if cur == 2 else (seg["close"] < h["sma20"])
    cross = int((np.sign(seg["close"] - h["sma20"]).diff().fillna(0) != 0).sum())
    if cur in (1, 3):
        word = "suelo" if cur == 1 else "techo"
        return None, (f"Transición ({word}): el precio ha cruzado la SMA20 {cross} veces en las "
                      f"{n} velas de la etapa.")
    if cur not in (2, 4):
        return None, ""
    pct = float(side.mean())
    green = float((seg["close"] > seg["open"]).mean())
    candles = green if cur == 2 else 1 - green
    # Pivotes formados dentro de la etapa y ya confirmados
    col, src = ("is_pl", "low") if cur == 2 else ("is_ph", "high")
    pts = seg[src][h[col].to_numpy() & (np.arange(n) < n - k)].to_numpy()
    mono = len(pts) < 2 or bool(np.all(np.diff(pts) > 0) if cur == 2 else np.all(np.diff(pts) < 0))
    lado, color = ("sobre", "verdes") if cur == 2 else ("bajo", "rojas")
    rel = "mínimos relevantes crecientes" if cur == 2 else "máximos relevantes decrecientes"
    fails = []
    if pct < VALID_PCT:
        fails.append(f"cierre {lado} la SMA20 solo el {pct:.0%} de las velas (pide {VALID_PCT:.0%})")
    if candles <= 0.5:
        fails.append(f"velas {color} solo el {candles:.0%}")
    if not mono:
        fails.append(f"{rel} rotos")
    detail = (f"{n} velas en la etapa: cierre {lado} la SMA20 el {pct:.0%}, velas {color} el "
              f"{candles:.0%}, {len(pts)} {rel.split()[0]} relevantes"
              f"{' en orden' if mono and len(pts) >= 2 else ''}.")
    if fails:
        return False, f"Etapa {cur} sin validar: " + "; ".join(fails) + ". " + detail
    return True, f"Etapa {cur} validada. " + detail


def _p(x: float) -> str:
    return f"{x:,.0f}" if abs(x) >= 1000 else f"{x:,.2f}" if abs(x) >= 1 else f"{x:.4g}"


def reason(row: pd.Series, close: float) -> str:
    """Por qué está en esa etapa (pasos 1 y 4)."""
    st = int(row["p4"])
    f, s = row["sma20"], row["sma40"]
    side = lambda m: "sobre" if close > m else "bajo"
    trend = lambda d: "al alza" if d > 0 else "a la baja" if d < 0 else "plana"
    medias = (f"Precio {side(f)} la SMA20 ({_p(f)}) y {side(s)} la SMA40 ({_p(s)}); "
              f"SMA20 {trend(row['sma20_diff'])} y {'sobre' if f > s else 'bajo'} la SMA40, "
              f"SMA40 {trend(row['sma40_diff'])}.")
    if st == 4:
        lvl = f" ({_p(row['ph'])})" if not pd.isna(row["ph"]) else ""
        return (f"Mantiene la etapa: ningún cierre ha superado el último máximo relevante{lvl}. "
                + medias)
    if st == 2:
        lvl = f" ({_p(row['pl'])})" if not pd.isna(row["pl"]) else ""
        return f"Mantiene la etapa: ningún cierre ha perdido el último mínimo relevante{lvl}. " + medias
    if st == 1:
        lvl = f" ({_p(row['pl'])})" if not pd.isna(row["pl"]) else ""
        return ("Pasa a 2 con las dos medias al alza y la SMA20 sobre la SMA40; vuelve a 4 con las "
                f"dos a la baja, la SMA20 bajo la SMA40 y un cierre bajo el último mínimo relevante{lvl}. "
                + medias)
    if st == 3:
        lvl = f" ({_p(row['ph'])})" if not pd.isna(row["ph"]) else ""
        return ("Pasa a 4 con las dos medias a la baja y la SMA20 bajo la SMA40; vuelve a 2 con las "
                f"dos al alza, la SMA20 sobre la SMA40 y un cierre sobre el último máximo relevante{lvl}. "
                + medias)
    return "Aún sin señal de avance ni de declive. " + medias


def _entry(hist: pd.DataFrame) -> str:
    """Cómo salió de la etapa 2 o 4 la vela que abrió la 3 o la 1 actual (paso 4)."""
    st = hist["p4"].to_numpy()
    t = _start(st)
    if t == 0:
        return ""
    row, when = hist.iloc[t], hist.index[t].strftime("%Y-%m-%d %H:%M").removesuffix(" 00:00")
    if st[t] == 1:
        how = {"max": f"cerró sobre el último máximo relevante ({_p(row['ph'])})",
               "medias": "cerró sobre las dos medias con la SMA20 sin bajar, antes de superar el último máximo relevante"
               }.get(row["how"], "")
        return f"Salió de la etapa 4 en la vela del {when}: {how}. " if how else ""
    how = {"min": f"cerró bajo el último mínimo relevante ({_p(row['pl'])})",
           "medias": "cerró bajo las dos medias con la SMA20 sin subir, antes de perder el último mínimo relevante"
           }.get(row["how"], "")
    return f"Salió de la etapa 2 en la vela del {when}: {how}. " if how else ""


def divergence(stage: int | None, p4: int | None, close: float | None = None,
               invalid: float | None = None) -> str | None:
    """Aviso cuando Power4 va contra la tendencia de Weinstein: Weinstein en 2 y Power4 en 3 o 4,
    o Weinstein en 4 y Power4 en 1 o 2. Power4, con medias más cortas, suele girar antes; es el
    momento de revisar, no una señal de cambio (Power4 no predijo mejor en la validación)."""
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


def incipient(close: pd.Series) -> tuple[int, str]:
    """Sin velas para la SMA40 no hay etapa confirmada: «posible» 4 o 2 según la pendiente de la SMA20."""
    s20 = ind.sma(close, FAST)
    f, d, c = s20.iloc[-1], s20.iloc[-1] - s20.iloc[-2], close.iloc[-1]
    if np.isnan(d) or d == 0:
        return 0, f"Sin etapa: menos de {SLOW} velas y la SMA20 plana."
    st, word = (4, "bajista") if d < 0 else (2, "alcista")
    side = "sobre" if c > f else "bajo"
    return st, (f"Posible E{st} (incipiente): media de 20 {word}, estructura aún sin confirmar "
                f"(menos de {SLOW} velas, sin SMA40). Precio {side} la SMA20 ({_p(f)}).")


def latest(df: pd.DataFrame, pivot_k: int = PIVOT_K,
           current: pd.Series | None = None) -> tuple[int | None, str]:
    """(etapa, motivo) de la última vela cerrada, o de la vela en curso si se pasa `current` (los
    marcos de LIVE); (None, '') con menos de FAST velas."""
    if current is not None:
        df = pd.concat([df, current.to_frame().T.astype(float)])
    if len(df) <= FAST:
        return None, ""
    if len(df) < SLOW:
        return incipient(df["close"])
    hist = classify(df, pivot_k)
    row = hist.iloc[-1]
    why = reason(row, float(df["close"].iloc[-1]))
    if row["p4"] in (1, 3):
        why = _entry(hist) + why
    _, check = validate(df, hist, pivot_k)
    return int(row["p4"]), (why + " " + check).strip()
