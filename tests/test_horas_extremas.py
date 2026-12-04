import numpy as np
import pandas as pd
import pytest

from etapas import horas_extremas as HE
from etapas import simulador as S

FEE = 0.003


def test_crecimiento_sube_y_baja():
    g0, g1 = HE.crecimiento(np.array([1.0, 1.1, 1.0]), FEE)
    k = FEE / (1 - FEE)
    assert g1 == pytest.approx(k * 0.1)                       # sube: paga token1
    assert g0 == pytest.approx(k * (1 / 1.0 - 1 / 1.1))       # baja: paga token0


def test_dentro_de_la_banda_lo_cobra_todo():
    sp = np.array([1.0, 1.02, 0.99, 1.01])
    g0, g1 = HE.crecimiento(sp, FEE)
    x = HE.partes(sp, FEE, g0, g1, 1, 1)
    assert x["r0"] == pytest.approx(1) and x["r1"] == pytest.approx(1)


def test_latigazo_lejos_solo_cobra_el_tramo_dentro():
    sp = np.array([1.0, 0.6, 1.0])                            # -64 % y vuelta en la misma hora
    g0, g1 = HE.crecimiento(sp, FEE)
    x = HE.partes(sp, FEE, g0, g1, 1, 1)
    q = np.sqrt(1.2)
    assert x["r1"] == pytest.approx((1 - 1 / q) / 0.4)
    assert x["r0"] == pytest.approx((q - 1) / (1 / 0.6 - 1))
    assert x["r0"] < x["r1"] < 0.25


def test_si_no_cuadra_no_se_corrige():
    sp = np.array([1.0, 0.6, 1.0])
    g0, g1 = HE.crecimiento(sp, FEE)
    assert HE.partes(sp, FEE, g0 * 2, g1 * 2, 1, 1) is None


def test_aplicar_solo_toca_las_horas_comprobadas():
    pool = {"chain": "ethereum", "pool_id": "0xa"}
    df = pd.DataFrame({"hour": pd.date_range("2026-10-29 21:00", periods=3, freq="h"),
                       "fee_growth0": [1.0, 10.0, 1.0], "fee_growth1": [2.0, 20.0, 2.0]})
    datos = {"ethereum|0xa": {"2026-10-29 22:00": {"r0": 0.5, "r1": 0.25}, "2026-10-29 23:00": {"sin_cuadrar": True}}}
    r = HE.aplicar(pool, df.copy(), datos)
    assert list(r["fee_growth0"]) == [1, 5, 1] and list(r["fee_growth1"]) == [2, 5, 2]
    assert HE.aplicar(pool, df.copy(), {}).equals(df)         # sin caché, igual


def test_gas_hoy_sin_red_usa_el_fijo():
    assert S.gas_hoy("ethereum") == S.GAS["ethereum"] and S.gas_hoy("base") == 0.05


def test_gas_hoy_con_red(monkeypatch):
    from types import SimpleNamespace
    from etapas import data, pools
    monkeypatch.setattr(pools, "_rpc", lambda c, m, p: hex(10 ** 9))      # 1 gwei
    monkeypatch.setattr(data, "fetch_candles", lambda *a: SimpleNamespace(current={"close": 2000.0}))
    assert S.gas_hoy("ethereum") == pytest.approx(1.0)


def test_peso_hora_pico():
    n = 200
    df = pd.DataFrame({"hour": pd.date_range("2026-11-01", periods=n + 1, freq="h")})
    q = np.ones(n)
    q[50] = 100.0
    h = S.History({}, df, np.zeros(n), np.zeros(n), q, np.zeros(n), 1.0, 1.0, 1.0, 0.003, df["hour"].iloc[-1])
    assert h.peso_hora_pico() == pytest.approx(100 / 299)
