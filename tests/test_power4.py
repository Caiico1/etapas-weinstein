"""Etapa Power4 (reglas de MetaPro): entradas, permanencia y salidas sobre series controladas."""
import numpy as np
import pandas as pd

from etapas import power4
from etapas.rutina import diff


def _df(close) -> pd.DataFrame:
    close = np.asarray(close, dtype=float)
    idx = pd.date_range("2024-01-01", periods=len(close), freq="D", tz="UTC")
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99,
                         "close": close, "volume": 1.0}, index=idx)


def test_needs_sma20():
    assert power4.latest(_df(np.linspace(100, 120, 19)), 3) == (None, "")


def test_short_history_is_incipient():
    """Con menos de 40 velas (JUP en mensual) MetaPro da «Posible E4 (incipiente)» por la SMA20."""
    stage, why = power4.latest(_df(np.linspace(200, 100, 35)), 3)
    assert stage == 4 and "Posible E4 (incipiente)" in why
    assert power4.latest(_df(np.linspace(100, 200, 35)), 3)[0] == 2


def test_live_candle_can_change_stage():
    """Mensual: la vela en curso cuenta (BTC pasó de 1 a 4 en nov-2026 sin cerrar vela)."""
    df = _df(np.concatenate([np.linspace(100, 200, 50), [190, 185, 180, 185, 190],
                             np.linspace(195, 230, 15)]))
    closed, _ = power4.latest(df, 3)
    cur = df.iloc[-1].copy()
    cur[["open", "high", "low", "close"]] = [60.0, 61.0, 59.0, 60.0]
    live, _ = power4.latest(df, 3, cur)
    assert closed == 2 and live == 3


def test_uptrend_is_advance_and_downtrend_decline():
    assert power4.latest(_df(np.linspace(100, 200, 80)), 3)[0] == 2
    assert power4.latest(_df(np.linspace(200, 100, 80)), 3)[0] == 4


def _zigzag(start, step, waves=14):
    """Tendencia con ondas (5 velas a favor, 3 en contra) para que haya máximos y mínimos relevantes."""
    out, p = [], start
    for _ in range(waves):
        for d in [step] * 5 + [-step * 0.6] * 3:
            p += d
            out.append(p)
    return np.array(out)


def test_relevant_needs_three_strictly_lower_each_side():
    close = np.array([10, 11, 12, 15, 12, 11, 10, 9, 10, 11, 12, 12, 11, 10, 9], dtype=float)
    ph, pl = power4.relevant(_df(close), 3)
    assert ph.iloc[3] and not ph.iloc[10] and not ph.iloc[11]   # 12-12: empate, no es relevante
    assert pl.iloc[7]


def test_decline_ends_only_on_close_above_last_relevant_high():
    down = _zigzag(300, -3)
    hist = power4.classify(_df(down), 3)
    assert hist["p4"].iloc[-1] == 4
    ph = hist["ph"].iloc[-1]
    assert down[-1] < ph
    # Mecha por encima del máximo relevante, cierre por debajo: sigue en 4
    wick = _df(np.concatenate([down, [ph * 0.995]]))
    wick.iloc[-1, wick.columns.get_loc("high")] = ph * 1.02
    assert power4.classify(wick, 3)["p4"].iloc[-1] == 4
    # Cierre por encima: pasa a 1 en esa vela
    st = power4.classify(_df(np.concatenate([down, [ph * 1.005]])), 3)
    assert st["p4"].iloc[-1] == 1 and st["how"].iloc[-1] == "max"


def test_accumulation_returns_to_decline_only_below_last_relevant_low():
    """BTC 6H (1-dic-2026): con medias casi planas, la 1 no vuelve a 4 sin perder el mínimo."""
    down = _zigzag(300, -3)
    hist = power4.classify(_df(down), 3)
    base = np.concatenate([down, [hist["ph"].iloc[-1] * 1.005]])   # abre la etapa 1
    pl = power4.classify(_df(base), 3)["pl"].iloc[-1]                # mínimo relevante vigente
    # Recae con las medias bajando, pero sobre el último mínimo relevante: sigue en 1
    stay = power4.classify(_df(np.concatenate([base, [pl * 1.003] * 3])), 3)
    assert stay["p4"].iloc[-4] == 1 and (stay["p4"].iloc[-3:] == 1).all()
    # Cierra bajo el mínimo relevante: vuelve a 4
    back = power4.classify(_df(np.concatenate([base, [pl * 0.99]])), 3)
    assert back["p4"].iloc[-1] == 4


def test_advance_ends_in_distribution_on_close_below_last_relevant_low():
    up = _zigzag(100, 3)
    hist = power4.classify(_df(up), 3)
    assert hist["p4"].iloc[-1] == 2
    pl = hist["pl"].iloc[-1]
    st = power4.classify(_df(np.concatenate([up, [pl * 0.995]])), 3)
    assert st["p4"].iloc[-1] == 3 and st["how"].iloc[-1] == "min"


def test_stage_two_needs_both_averages_rising_and_sma20_above():
    """Rebote corto tras una caída: el precio sube sobre las medias pero la SMA40 sigue bajando."""
    st = power4.classify(_df(np.concatenate([np.linspace(200, 100, 80), np.linspace(100, 125, 6)])), 3)
    assert st["p4"].iloc[-1] in (1, 4)
    assert (st["p4"].iloc[-6:] != 2).all()


def test_advance_ends_when_price_sinks_below_both_averages():
    """AAVE mensual (2-dic-2026): un mínimo relevante muy bajo (mecha) no deja la 2 viva."""
    up = _zigzag(100, 3)
    df = _df(np.concatenate([up, np.linspace(up[-1], up[-1] * 0.8, 8)]))
    df.iloc[-20, df.columns.get_loc("low")] = 1.0
    assert 3 in power4.classify(df, 3)["p4"].iloc[-8:].to_numpy()


def test_validation_of_clean_trends():
    up = _df(np.linspace(100, 200, 80))
    up["open"] = up["close"] * 0.995                      # todas verdes
    ok, text = power4.validate(up, power4.classify(up, 3), 3)
    assert ok and "Etapa 2 validada" in text
    up["open"] = up["close"] * 1.005                      # todas rojas: no valida la 2
    ok, text = power4.validate(up, power4.classify(up, 3), 3)
    assert ok is False and "velas verdes solo el 0%" in text


def test_reason_mentions_rule():
    stage, why = power4.latest(_df(np.linspace(200, 100, 80)), 3)
    assert stage == 4 and "último máximo relevante" in why and "SMA20" in why


def test_power4_change_is_reported():
    prev = {"ETH": {"1d": {"etapa": 3, "transicion": "", "power4": 4}}}
    curr = {"ETH": {"1d": {"etapa": 3, "transicion": "", "power4": 1}}}
    assert [c["texto"] for c in diff(prev, curr)] == ["Power4 4 → 1"]
    # Instantáneas anteriores sin Power4: no es un cambio
    prev["ETH"]["1d"].pop("power4")
    assert diff(prev, curr) == []


def test_divergence_only_against_the_trend():
    assert power4.divergence(2, 2) is None and power4.divergence(4, 4) is None
    assert power4.divergence(1, 4) is None and power4.divergence(3, 2) is None   # sin tendencia
    assert power4.divergence(2, 3) and power4.divergence(4, 1)
    text = power4.divergence(2, 4, 80154, 79800)
    assert "Weinstein en 2 (Alcista) y Power4 en 4 (Declive)" in text
    assert "cierre bajo 79,800 (a 0.4% del cierre)" in text
    assert "sobre" in power4.divergence(4, 1, 100, 110)
