"""Velas de pares retirados del exchange: no se usan como si fueran de hoy (sin red)."""
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from etapas import data as D
from etapas.config import TIMEFRAMES

DIA = 86_400_000


def _ex(markets, dias_atras=0, precio=1.0):
    """Exchange falso con velas diarias que terminan hace `dias_atras` días."""
    hoy = int(pd.Timestamp.now(tz="UTC").normalize().timestamp() * 1000)
    rows = [[hoy - (dias_atras + i) * DIA] + [precio] * 4 + [1.0] for i in range(40)][::-1]
    return NS(markets=markets, timeframes={"1d": "1d"}, milliseconds=lambda: hoy,
              fetch_ohlcv=lambda s, tf, since=0, limit=0: [r for r in rows if r[0] >= since])


def _usar(monkeypatch, **exs):
    monkeypatch.setattr(D, "SOURCES", [(n, "{sym}/USDT") for n in exs])
    monkeypatch.setattr(D, "_get_exchange", lambda n: exs[n])


def test_par_cruzado_retirado_pasa_a_la_siguiente_fuente(monkeypatch):
    _usar(monkeypatch, a=_ex({"UNI/ETH": {"active": False}}, 190, 0.0017), b=_ex({"UNI/ETH": {"active": True}}, 0, 0.0028))
    c = D.fetch_pair_candles("UNI", "ETH", TIMEFRAMES["1d"])
    assert c.source == "b UNI/ETH" and c.df["close"].iloc[-1] == 0.0028


def test_velas_viejas_sin_marcar_tambien_se_descartan(monkeypatch):
    _usar(monkeypatch, a=_ex({"UNI/ETH": {"active": True}, "UNI/USDT": {}}, 10))
    for f in (lambda: D.fetch_pair_candles("UNI", "ETH", TIMEFRAMES["1d"]), lambda: D.fetch_candles("UNI", TIMEFRAMES["1d"])):
        with pytest.raises(D.DataError, match="no tiene velas recientes"):
            f()


def test_unos_dias_sin_velas_no_bastan(monkeypatch):
    _usar(monkeypatch, a=_ex({"UNI/ETH": {"active": True}}, 3))
    assert len(D.fetch_pair_candles("UNI", "ETH", TIMEFRAMES["1d"]).df)


def test_par_en_dolares_retirado_y_orientacion(monkeypatch):
    _usar(monkeypatch, a=_ex({"X/USDT": {"active": False}, "X/ETH": {"active": False}}), b=_ex({"ETH/X": {"active": None}}))
    with pytest.raises(D.DataError, match="ya no cotiza"):
        D.fetch_candles("X", TIMEFRAMES["1d"])
    assert D.canonical_pair("X", "ETH") == ("ETH", "X")           # la orientación, la del que cotiza hoy


def test_marcos_largos_no_dan_falsos_viejos():
    now = pd.Timestamp("2026-11-30 16:00", tz="UTC")
    for tf, inicio in (("1w", "2026-11-23"), ("1M", "2026-11-01"), ("1M", "2026-10-31")):
        D._check_fresh(pd.DataFrame(index=[pd.Timestamp(inicio, tz="UTC")]), tf, now, "X")
    with pytest.raises(D.DataError):
        D._check_fresh(pd.DataFrame(index=[pd.Timestamp("2026-05-18", tz="UTC")]), "1w", now, "X")
