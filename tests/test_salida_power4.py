"""Salida de pools de Power4 (adoptada el 9-dic-2026): cerrar a USDC si el semanal pasa a E3 o E4 después
de abrir y en esa vela el IL es peor que −5 %; en la rutina, en el seguimiento y en /pool."""
from types import SimpleNamespace

import numpy as np
import pandas as pd

from etapas import power4 as P4
from etapas import rutina as R


def _weekly(close) -> pd.DataFrame:
    close = np.asarray(close, dtype=float)
    idx = pd.date_range("2020-01-06", periods=len(close), freq="7D", tz="UTC")
    opn = np.concatenate([[close[0]], close[:-1]])
    return pd.DataFrame({"open": opn, "high": close * 1.01, "low": close * 0.99, "close": close}, index=idx)


def _wave(start, step, waves):
    out, p = [], start
    for _ in range(waves):
        for d in [step] * 5 + [-step * 0.6] * 3:
            p += d
            out.append(p)
    return out


def _subida_y_caida():
    """Tendencia alcista larga (E2) y después una caída fuerte (debe acabar en E3 o E4)."""
    return _weekly(_wave(100, 4, 10) + _wave(_wave(100, 4, 10)[-1], -6, 6))


def _primer_cambio(df):
    st = P4.classify(df)["p4"].astype(int).to_numpy()
    for i in range(1, len(st)):
        if st[i] in P4.EXIT_STAGES and st[i] != st[i - 1]:
            return i
    return None


def _rango(df, i, ancho):
    p0 = float(df["close"].iloc[i - 10])
    return p0 * (1 - ancho), p0 * (1 + ancho)


def test_il_de_la_posicion():
    assert abs(P4.il_lp(100, 100, 77, 130)) < 1e-12
    assert -0.08 < P4.il_lp(100, 77, 77, 130) < -0.06          # borde de abajo de ±30 %: ≈ −6,9 %
    assert P4.il_lp(100, 60, 77, 130) < P4.il_lp(100, 77, 77, 130)


def test_sale_con_il_grande_y_se_queda_con_il_pequeno():
    df = _subida_y_caida()
    i = _primer_cambio(df)
    antes = df.index[i - 10].tz_localize(None)
    # Rango estrecho: la caída hasta la vela del cambio deja un IL grande → SALIR
    lo, hi = _rango(df, i, 0.05)
    p0, pc = float(df["close"].iloc[i - 10]), float(df["close"].iloc[i])
    if P4.il_lp(p0, pc, lo, hi) < P4.IL_EXIT:
        accion, why = P4.exit_signal(df, antes, lo, hi)
        assert accion == P4.SALIR and "IL de" in why and "USDC" in why
    # Mismo cambio con el precio de entrada igual al de la vela: IL nulo → MANTENER, y ya no decide la etapa
    accion, why = P4.exit_signal(df, antes, pc * 0.7, pc * 1.3, entry=pc)
    assert accion == P4.MANTENER and "no se sale" in why


def test_revisar_sin_rango_y_mantener_sin_cambio():
    df = _subida_y_caida()
    i = _primer_cambio(df)
    antes = df.index[i - 10].tz_localize(None)
    assert P4.exit_signal(df, antes)[0] == P4.REVISAR
    despues = (df.index[-1] + pd.Timedelta(days=8)).tz_localize(None)
    accion, why = P4.exit_signal(df, despues, 1.0, 2.0)
    assert accion == P4.MANTENER and "sin cambio" in why


def test_sin_fecha_decide_solo_en_la_vela_del_cambio():
    df = _subida_y_caida()
    i = _primer_cambio(df)
    pc = float(df["close"].iloc[i])
    accion, _ = P4.exit_signal(df.iloc[: i + 1], None, pc * 0.9, pc * 1.5, entry=pc * 1.4)
    assert accion == P4.SALIR
    assert P4.exit_signal(df.iloc[: i + 1])[0] == P4.REVISAR
    assert P4.exit_signal(None)[0] == P4.SIN_DATOS
    assert P4.exit_signal(df.iloc[:30])[0] == P4.SIN_DATOS


def test_fecha_en_la_nota():
    assert P4.parse_opened("semanal · Base · abierta 2026-12-10") == pd.Timestamp(2026, 12, 10)
    assert P4.parse_opened("abierta 10/12/2026") == pd.Timestamp(2026, 12, 10)
    assert P4.parse_opened("sin fecha") is None
    assert P4.parse_opened("31/02/2026") is None
    assert P4.parse_entry("semanal · entrada 2.650,5") == 2650.5 and P4.parse_entry("sin") is None


def test_rutina_avisa_con_la_salida_de_power4():
    df = _subida_y_caida()
    i = _primer_cambio(df)
    abierta = df.index[i - 10].strftime("%Y-%m-%d")
    pc = float(df["close"].iloc[i])
    asset = SimpleNamespace(kind="cripto", timeframes={"1w": SimpleNamespace(status="ok", candles=df.iloc[: i + 3])})
    item = {"estado": "dentro", "precio": 1.0, "texto": "dentro", "aviso": False,
            "simbolo": "ETH", "min": pc * 0.9, "max": pc * 1.5}
    R.p4_exit_hint(item, f"semanal · Base · abierta {abierta} · entrada {pc * 1.4:.2f}", asset)
    assert item["salida_p4"] == "SALIR" and item["aviso"] and "Power4" in item["texto"]
    assert "salir (Power4)" in R.alert_state(item)
    par = SimpleNamespace(kind="par", timeframes=asset.timeframes)
    item2 = {"estado": "dentro", "precio": 1.0, "texto": "dentro", "aviso": False}
    R.p4_exit_hint(item2, "", par)
    assert "salida_p4" not in item2 and item2["texto"] == "dentro"


def test_seguimiento_la_salida_de_power4_manda():
    from etapas import seguimiento as SG
    t = SG.Tracking("base", "v3", 1, base="ETH", quote="USDC", status="dentro")
    t.today = {"decision": "abrir", "paso1": "x", "motivo": "y", "ciclo": "semanal", "pool": "p",
               "salida_p4": {"accion": "SALIR", "motivo": "el semanal pasó a E4", "fecha_indicada": True}}
    assert SG.action(t).startswith("**Salir (Power4)**")
    ex = SG.exit_text(t)
    assert "Salida (Power4, semanal" in ex and "SALIR**" in ex and "--precio" in ex
