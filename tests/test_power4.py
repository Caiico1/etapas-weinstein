"""Etapa Power4 según el manual: ciclo sin saltos, disparadores a cierre, rangos, cancelaciones,
calidad («sin validar») y semáforos de alineamiento."""
import numpy as np
import pandas as pd
import pytest

from etapas import power4
from etapas.rutina import diff, light_alerts


def _df(close, high=None, low=None) -> pd.DataFrame:
    close = np.asarray(close, dtype=float)
    idx = pd.date_range("2020-01-01", periods=len(close), freq="D", tz="UTC")
    opn = np.concatenate([[close[0]], close[:-1]])
    hi = close * 1.01 if high is None else high          # mecha propia: sin empates con la vela vecina
    lo = close * 0.99 if low is None else low
    return pd.DataFrame({"open": opn, "high": hi, "low": lo, "close": close, "volume": 1.0}, index=idx)


def _zigzag(start, step, waves=14):
    """Tendencia con ondas (5 velas a favor, 3 en contra) para que haya máximos y mínimos relevantes."""
    out, p = [], start
    for _ in range(waves):
        for d in [step] * 5 + [-step * 0.6] * 3:
            p += d
            out.append(p)
    return np.array(out)


def _random(seed, n=600):
    r = np.random.default_rng(seed)
    return 100 * np.exp(np.cumsum(r.normal(0, 0.03, n)))


def _with(df, close, high=None, low=None):
    """Añade una vela; sus niveles no dependen de ella (solo de pivotes anteriores)."""
    t = df.index[-1] + pd.Timedelta(days=1)
    o = df["close"].iloc[-1]
    row = {"open": o, "close": close, "high": high or max(o, close) * 1.001,
           "low": low or min(o, close) * 0.999, "volume": 1.0}
    return pd.concat([df, pd.DataFrame([row], index=[t])])


def _level(df, col):
    """Nivel «up» o «down» que regirá en la vela siguiente."""
    return power4.classify(_with(df, df["close"].iloc[-1]))[col].iloc[-1]


def test_needs_more_than_sma20():
    assert power4.evaluate(_df(np.linspace(100, 120, 19))) is None
    assert power4.latest(_df(np.linspace(100, 120, 19))) == (None, "")


def test_relevant_needs_three_strictly_beyond_each_side():
    c = np.array([10, 11, 12, 15, 12, 11, 10, 9, 10, 11, 12, 12, 11, 10, 9], dtype=float)
    ph, pl = power4.relevant(_df(c, high=c, low=c), 3)
    assert ph[3] and not ph[10] and not ph[11]           # 12-12: empate, no es relevante
    assert pl[7]


@pytest.mark.parametrize("seed", range(20))
def test_never_skips_stages(seed):
    assert power4.jumps(power4.classify(_df(_random(seed)))) == []


def _ma_exit(h, s40, t):
    """Salida por medias (7-dic-2026): 3 cierres seguidos bajo la SMA20, o cierre bajo la SMA20 y la
    SMA40 con la SMA20 sin subir."""
    c, f = h["close"].to_numpy(), h["sma20"].to_numpy()
    three = t >= 2 and bool(np.all(c[t - 2:t + 1] < f[t - 2:t + 1]))
    both = c[t] < f[t] and c[t] < s40[t] and h["sma20_diff"].iloc[t] <= 0
    return three or both


@pytest.mark.parametrize("seed", range(20))
def test_each_change_meets_its_trigger_on_close(seed):
    df = _df(_random(seed))
    h = power4.classify(df)
    s40 = df["close"].rolling(40).mean().to_numpy()
    e = h["p4"].to_numpy()
    for t in range(1, len(h)):
        a, b, r = e[t - 1], e[t], h.iloc[t]
        if a == b or a == 0:
            continue
        if (a, b) == (4, 1):
            assert r.close > r.up
        elif (a, b) == (1, 2):
            assert r.close > r.up and r.sma20_diff > 0
        elif (a, b) == (2, 3):
            assert r.close < r.down or (r.how == "medias" and _ma_exit(h, s40, t))
        elif (a, b) == (3, 4):
            assert r.close < r.down and r.sma20_diff < 0
        elif (a, b) == (1, 4):
            assert ((r.close < r.down and r.how == "cancela")
                    or (r.how == "medias" and _ma_exit(h, s40, t)))
        elif (a, b) == (3, 2):
            assert r.close > r.up and r.how == "cancela"


def test_start_from_structure():
    assert power4.classify(_df(_zigzag(300, -3)))["p4"].iloc[-1] == 4
    assert power4.classify(_df(_zigzag(100, 3)))["p4"].iloc[-1] == 2


def test_decline_to_accumulation_on_close_not_wick():
    df = _df(_zigzag(300, -3))
    lvl = _level(df, "up")
    assert power4.classify(_with(df, lvl * 0.995, high=lvl * 1.03))["p4"].iloc[-1] == 4
    h = power4.classify(_with(df, lvl * 1.005))
    assert h["p4"].iloc[-1] == 1 and h["how"].iloc[-1] == "max"


def test_advance_to_distribution_on_close_not_wick():
    df = _df(_zigzag(100, 3))
    lvl = _level(df, "down")
    assert power4.classify(_with(df, lvl * 1.005, low=lvl * 0.97))["p4"].iloc[-1] == 2
    h = power4.classify(_with(df, lvl * 0.995))
    assert h["p4"].iloc[-1] == 3 and h["how"].iloc[-1] == "min"


def test_failed_base_goes_back_to_4_from_the_base_top():
    df = _df(_zigzag(300, -3))
    df = _with(df, _level(df, "up") * 1.005)                # abre la etapa 1
    support, top = _level(df, "down"), _level(df, "up")
    r = _with(df, support * 0.99)                           # pierde el soporte a cierre
    h = power4.classify(r)
    assert h["p4"].iloc[-1] == 4 and h["how"].iloc[-1] == "cancela"
    assert _level(r, "up") == pytest.approx(top)            # nivel de partida: techo de la base


def test_failed_top_goes_back_to_2_from_the_top_floor():
    df = _df(_zigzag(100, 3))
    df = _with(df, _level(df, "down") * 0.995)              # abre la etapa 3
    resistance, floor = _level(df, "up"), _level(df, "down")
    r = _with(df, resistance * 1.01)
    h = power4.classify(r)
    assert h["p4"].iloc[-1] == 2 and h["how"].iloc[-1] == "cancela"
    assert _level(r, "down") == pytest.approx(floor)


def test_distribution_to_decline_needs_red_sma20():
    df = _df(_zigzag(100, 3))
    df = _with(df, _level(df, "down") * 0.995)              # etapa 3, SMA20 aún verde
    h = power4.classify(_with(df, _level(df, "down") * 0.999))
    assert h["sma20_diff"].iloc[-1] > 0 and h["p4"].iloc[-1] == 3


def test_stuck_stage_leaves_by_moving_averages():
    """AAVE mensual (2-dic-2026): E2 viva por una mecha lejana, con el precio hundido bajo la SMA20.
    Desde el 7-dic-2026 la salida por medias la pasa a 3 (antes solo quedaba «sin validar»)."""
    up = _zigzag(100, 3)
    df = _df(np.concatenate([up, np.linspace(up[-1], up[-1] * 0.7, 12)]))
    last_low = np.flatnonzero(power4.relevant(df.iloc[:len(up)], 3)[1])[-1]
    df.iloc[last_low, df.columns.get_loc("low")] = 1.0
    h = power4.classify(df)
    assert h["p4"].iloc[-1] == 4 and "medias" in set(h["how"].iloc[len(up):])


def test_live_candle_counts_for_the_stage():
    df = _df(_zigzag(100, 3))
    cur = df.iloc[-1].copy()
    cur[["open", "high", "low", "close"]] = [cur["close"], cur["close"], 1.0, 2.0]
    cur.name = df.index[-1] + pd.Timedelta(days=1)
    assert power4.evaluate(df)["stage"] == 2
    assert power4.evaluate(df, cur)["stage"] == 3


def test_reason_mentions_trigger():
    ev = power4.evaluate(_df(_zigzag(300, -3)))
    assert ev["stage"] == 4 and "Pasa a 1 con un cierre sobre el último máximo relevante" in ev["reason"]


def test_alignment_and_lights():
    assert power4.alignment(2, 2) == "alcista" and power4.alignment(4, 4) == "bajista"
    assert power4.alignment(4, 3) == power4.alignment(2, 4) == "quieto"
    assert power4.alignment(2, 2, (True, False)) == "quieto"          # una E2 sin validar no alinea
    s = power4.lights({"1M": (4, True), "1w": (4, True), "1d": (2, False)})
    assert s["largo"] == ("bajista", "mensual en 4 y semanal en 4")
    assert s["swing"] == ("quieto", "semanal en 4 y diario en 2 débil")
    # El swing no exige validez (3-dic-2026); el largo plazo sí
    s = power4.lights({"1M": (2, False), "1w": (2, True), "1d": (2, False)})
    assert s["largo"][0] == "quieto"
    assert s["swing"] == ("alcista", "semanal en 2 y diario en 2 débil")


def test_power4_change_is_reported():
    prev = {"ETH": {"1d": {"etapa": 3, "transicion": "", "power4": 4}}}
    curr = {"ETH": {"1d": {"etapa": 3, "transicion": "", "power4": 1}}}
    assert [c["texto"] for c in diff(prev, curr)] == ["Power4 4 → 1"]
    prev["ETH"]["1d"].pop("power4")                       # instantáneas antiguas sin Power4
    assert diff(prev, curr) == []


def test_light_change_is_reported():
    tf = lambda p4, ok: {"etapa": 3, "transicion": "", "power4": p4, "power4_valida": ok}
    prev = {"BTC": {"1M": tf(4, False), "1w": tf(4, True), "1d": tf(3, None)}}
    curr = {"BTC": {"1M": tf(4, True), "1w": tf(4, True), "1d": tf(4, False)}}
    assert [a["texto"] for a in light_alerts(prev, curr)] == [
        "semáforo Power4 largo plazo: quieto → bajista (mensual en 4 y semanal en 4)",
        "semáforo Power4 swing: quieto → bajista (semanal en 4 y diario en 4 débil)"]
    for v in prev["BTC"].values():                        # instantánea anterior sin «power4_valida»
        v.pop("power4_valida")
    assert light_alerts(prev, curr) == []


def test_divergence_only_against_the_trend():
    assert power4.divergence(2, 2) is None and power4.divergence(4, 4) is None
    assert power4.divergence(1, 4) is None and power4.divergence(3, 2) is None   # sin tendencia
    assert power4.divergence(2, 3) and power4.divergence(4, 1)
    text = power4.divergence(2, 4, 80154, 79800)
    assert "Weinstein en 2 (Alcista) y Power4 en 4 (Declive)" in text
    assert "cierre bajo 79,800 (a 0.4% del cierre)" in text
    assert "sobre" in power4.divergence(4, 1, 100, 110)


def test_no_divergence_with_unvalidated_power4():
    """AAVE mensual (2-dic-2026): Weinstein 4 y Power4 en una E2 atascada sin validar: no avisa."""
    assert power4.divergence(4, 2, 95.86, 107.73, valid=False) is None
    assert power4.divergence(4, 2, 95.86, 107.73, valid=True)
    assert power4.divergence(4, 1, 100, 110, valid=False)          # la 1 no se valida: avisa igual


def test_weak_says_what_fails_against_its_threshold():
    fails = ["64 % sobre SMA20 (pide 95 %)", "27 % verdes (pide más del 50 %)"]
    assert power4.weak_detail(2, False, fails) == "64 % sobre SMA20 (pide 95 %) · 27 % verdes (pide más del 50 %)"
    assert power4.stage_name(2, False) == "Avance débil" and power4.stage_name(2, True) == "Avance"
    assert power4.weak_detail(2, True, fails) == "" and power4.weak_detail(1, None, []) == ""


def test_evaluate_gives_short_fails_when_unvalidated():
    """Una E2 con el precio hundido bajo la SMA20 dice qué falla, en corto."""
    for seed in range(40):
        c = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0, 0.04, 400)))
        df = pd.DataFrame({"open": np.r_[c[0], c[:-1]], "high": c * 1.02, "low": c * 0.98, "close": c},
                          index=pd.date_range("2020-01-01", periods=400, freq="D", tz="UTC"))
        ev = power4.evaluate(df)
        if ev and ev["stage"] in (2, 4):
            assert (ev["valid"] is False) == bool(ev["fails"])


def test_nearest_change_distance():
    # BTC semanal (3-dic-2026): E1, techo 87,396 y suelo 57,800 con el cierre en 60,013 → cancelación a 4
    assert power4.change_text(1, 60013, 87396, 57800) == "a E4: −3.7%"
    assert power4.change_text(2, 71.39, None, 70.58) == "a E3: −1.1%"
    assert power4.change_text(4, 4.74, 12.3, None) == "a E1: +159.5%"
    assert power4.change_text(0, 1.0, None, None) == ""


def test_base_fails_by_moving_averages_and_keeps_the_ceiling():
    """ETH mensual (7-dic-2026): una base que cae lejos de su suelo vuelve a 4 al perder las medias, y
    el disparador para volver a 1 parte del techo de la base fallida."""
    down = _zigzag(300, -3)
    df = _df(down)
    lvl = _level(df, "up")
    df = _with(df, lvl * 1.01)                                       # 4 → 1
    assert power4.classify(df)["p4"].iloc[-1] == 1
    floor = _level(df, "down")
    for _ in range(3):                                               # cierres bajo la SMA20, sobre el suelo
        df = _with(df, floor * 1.03)
    h = power4.classify(df)
    assert (h["close"].iloc[-3:] < h["sma20"].iloc[-3:]).all() and h["close"].iloc[-1] > floor
    assert h["p4"].iloc[-1] == 4 and "medias" in set(h["how"].iloc[-3:])
    assert "perdió las medias" in power4.evaluate(df)["reason"]
