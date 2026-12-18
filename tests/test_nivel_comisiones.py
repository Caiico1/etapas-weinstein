"""Nivel y escala de comisiones de los escenarios (etapas.nivel_comisiones), con series sintéticas."""
import math

import numpy as np
import pandas as pd
import pytest

from etapas import nivel_comisiones as NC
from etapas import simulador as S
from test_simulador import AV, POOL, _walk


def _con_pico(factor=5, dias=7):
    df = _walk(n=24 * 360, vol=0.002)
    ult = df["hour"] > df["hour"].iloc[-1] - pd.Timedelta(days=dias)
    df.loc[ult, ["fee_growth0", "fee_growth1"]] *= factor
    return S.features(POOL, df)


def test_factor_plazo_corrige_las_comisiones_segun_el_plazo():
    assert NC.factor_plazo(30) == pytest.approx(1.0)
    assert NC.factor_plazo(7) > 1 > NC.factor_plazo(90)
    assert NC.factor_plazo(180) == pytest.approx(6 ** -NC.EXPONENTE_PLAZO)
    assert NC.factor_plazo(1) == NC.factor_plazo(7)                # fuera de lo validado, se limita
    assert NC.factor_plazo(90, 0) == 1.0
    h = S.features(POOL, _walk(n=24 * 200))
    sin_nivel = NC.Politica(dias=None, ajuste=1.0)
    con = S.bootstrap(h, 24 * 90, 200, politica=sin_nivel, seed=2)
    sin = S.bootstrap(h, 24 * 90, 200, politica=sin_nivel.con(exponente=0), seed=2)
    assert con.q0 == pytest.approx(sin.q0 * NC.factor_plazo(90))


def test_la_escala_es_nivel_por_ajuste_por_plazo():
    h = _con_pico()
    for plazo in (7, 30, 60, 180):
        e = NC.escala(h, plazo)
        assert e.factor == pytest.approx(e.nivel * NC.AJUSTE_COMISIONES * NC.factor_plazo(plazo))
        assert e.ajuste == NC.AJUSTE_COMISIONES and e.plazo == NC.factor_plazo(plazo)
    c = NC.escala(h, 7).campos()
    assert c["escala_comisiones"] == pytest.approx(c["nivel_reciente"] * c["ajuste_comisiones"] * c["factor_plazo"])
    assert c["nivel_pico"] and "exponencial de 14 días" in c["nivel_nota"]   # la pantalla solo lo pinta
    assert NC.escala(S.features(POOL, _walk(n=24 * 360, vol=0.002)), 7).nota is None


def test_nivel_reciente_reescala_las_comisiones_de_los_escenarios():
    h = _con_pico(factor=0.5, dias=90)                              # las comisiones han caído a la mitad
    assert 0.5 < NC.nivel(h, 90) < 0.7                              # mitad frente a la media del año
    assert NC.nivel(h, None) == 1.0
    p = NC.Politica(ajuste=1.0)
    con = S.bootstrap(h, 24 * 30, 500, politica=p, seed=1)
    sin = S.bootstrap(h, 24 * 30, 500, politica=p.con(dias=None), seed=1)
    ef = NC.escala(h, 30, p).nivel                                  # a 30 días, la media exponencial de 14 d
    assert 0.45 < ef / NC.RECORTE_AJUSTE < 0.6
    assert con.q1 == pytest.approx(sin.q1 * ef * NC.factor_plazo(30))
    assert np.array_equal(con.sp, sin.sp)                           # el precio no cambia


def test_nivel_adaptativo_tras_un_pico_de_comisiones():
    h = _con_pico()                                                 # una semana cobrando 5 veces lo normal
    n90, n30, n7 = NC.nivel(h, 90), NC.nivel(h, 30), NC.nivel(h, 7)
    assert n7 / n90 > NC.PICO_RATIO
    ew = NC.nivel_ewma(h) * NC.RECORTE_AJUSTE
    assert n90 < ew < n7                                            # reacciona al pico sin anualizar la semana
    corto = NC.escala(h, 7)
    assert corto.nivel == pytest.approx(ew) and corto.pico > NC.PICO_RATIO and "exponencial" in corto.ventana
    assert NC.escala(h, 30).nivel == pytest.approx(ew)                               # hasta 30 días
    assert NC.escala(h, 60).nivel == pytest.approx(math.sqrt(n30 * n90))             # más allá, la regla del pico
    largo = NC.escala(h, 180)                                                        # fuera de lo medido
    assert (largo.nivel, largo.ventana, largo.pico) == (n90, "90 d", None)
    elegida = NC.escala(h, 7, NC.Politica(dias=30))                                  # ventana elegida: se respeta
    assert (elegida.nivel, elegida.ventana, elegida.pico) == (n30, "30 d", None)


def test_nivel_exponencial_no_salta_cuando_el_pico_sale_de_la_semana():
    df = _walk(n=24 * 360, vol=0.002)
    t = df["hour"].iloc[-1]
    dia = (df["hour"] > t - pd.Timedelta(days=8)) & (df["hour"] <= t - pd.Timedelta(days=7) + pd.Timedelta(hours=-12))
    df.loc[dia, ["fee_growth0", "fee_growth1"]] *= 30               # medio día de desplome justo al borde de la semana
    antes = NC.escala(S.features(POOL, df.iloc[:-24]), 7).factor
    despues = NC.escala(S.features(POOL, df), 7).factor
    assert abs(math.log(despues / antes)) < math.log(1.3)           # un día después, menos de un 30 % de cambio


def test_nivel_exponencial_recorta_los_dias_de_pico():
    df = _walk(n=24 * 360, vol=0.002)
    base = NC.nivel_ewma(S.features(POOL, df.copy()))
    t = df["hour"].iloc[-1]
    dias = (df["hour"] > t - pd.Timedelta(days=11)) & (df["hour"] <= t - pd.Timedelta(days=8))
    df.loc[dias, ["fee_growth0", "fee_growth1"]] *= 30              # tres días cobrando 30 veces lo normal
    h = S.features(POOL, df)
    sin, con = NC.nivel_ewma(h, recorte=None), NC.nivel_ewma(h)
    assert sin > 2 * base                                           # sin recorte, el pico arrastra la media
    assert con < 1.5 * base                                         # con recorte, cada día cuenta como mucho 7 × mediana
    y = np.ones(24 * 40)
    y[-24:] = 100
    r = NC.recortar_dias(y)
    assert r[-24:].sum() == pytest.approx(NC.RECORTE_DIA * 24) and np.array_equal(r[:-24], y[:-24])


def test_sin_pico_el_nivel_es_la_media_exponencial():
    h = S.features(POOL, _walk(n=24 * 360, vol=0.002))
    corto = NC.escala(h, 7)
    assert corto.nivel == pytest.approx(NC.nivel_ewma(h) * NC.RECORTE_AJUSTE)
    assert (corto.ventana, corto.pico) == ("media exponencial 14 d", None)
    largo = NC.escala(h, 60)
    assert (largo.nivel, largo.ventana, largo.pico) == (NC.nivel(h, 90), "90 d", None)


def test_la_politica_cambia_la_regla_sin_tocar_el_codigo():
    h = _con_pico()
    sin_recorte = NC.POR_DEFECTO.con(recorte=None, recorte_ajuste=1.0)
    assert NC.escala(h, 7, sin_recorte).nivel == pytest.approx(NC.nivel_ewma(h, recorte=None))
    vida21 = NC.POR_DEFECTO.con(ewma_vida=21, ewma_plazo=90)
    assert NC.escala(h, 60, vida21).nivel == pytest.approx(NC.nivel_ewma(h, vida=21) * NC.RECORTE_AJUSTE)
    assert NC.escala(h, 60, vida21).ventana == "media exponencial 21 d"
    assert NC.POR_DEFECTO == NC.Politica()                          # la por defecto no se modifica


def test_la_ventana_elegida_llega_a_todo_el_simulador(monkeypatch):
    """Antes, el estrés y el reajuste usaban siempre la ventana de 90 días aunque se eligiera otra."""
    h = _con_pico(factor=0.5, dias=30)
    for nombre, f in (("referencia_sin_riesgo", lambda chain: None), ("calibracion_pool", lambda *a, **k: None),
                      ("etapa_del_par", lambda pool, dias: None), ("timing_del_par", lambda pool, dias, precio=None: None),
                      ("aave_hoy", lambda pool: dict(AV))):
        monkeypatch.setattr(S, nombre, f)
    vistas = []
    original = NC.escala
    monkeypatch.setattr(NC, "escala", lambda hh, plazo, politica=NC.POR_DEFECTO:
                        vistas.append(politica) or original(hh, plazo, politica))
    p30 = NC.Politica(dias=30)
    d = S.run("x", "base", ["±10%"], dias=14, escenarios=100, h=h, politica=p30)
    assert len(vistas) >= 4 and all(v == p30 for v in vistas)       # bootstrap, run, reajuste y estrés
    assert d["nivel_ventana"] == "30 d" and d["nivel_dias"] == 30
    assert d["escala_comisiones"] == pytest.approx(original(h, 14, p30).factor)
