"""Simulador de escenarios: paridad con el backtest y propiedades del bootstrap (series sintéticas, sin BD)."""
import json
import math

import numpy as np
import pandas as pd
import pytest

from etapas import backtest as B
from etapas import simulador as S

POOL = {"chain": "base", "version": "v3", "pool_id": "0x0", "label": "WETH/USDC 0.05%", "fee": 500,
        "tick_spacing": 10, "symbol0": "WETH", "symbol1": "USDC", "dec0": 18, "dec1": 6}
POOL_INV = {**POOL, "label": "USDC/WETH 0.05%", "symbol0": "USDC", "symbol1": "WETH", "dec0": 6, "dec1": 18}


def _walk(n=24 * 40, seed=1, vol=0.004, g0=2e-14, g1=4e-5, pool=POOL, eth0=2000.0):
    rng = np.random.default_rng(seed)
    eth = eth0 * np.exp(np.cumsum(rng.normal(0, vol, n)))
    if pool["symbol0"] == "WETH":
        p_raw = eth / 10 ** (pool["dec0"] - pool["dec1"])
        usd0, usd1 = eth, np.ones(n)
    else:
        p_raw = (1 / eth) / 10 ** (pool["dec0"] - pool["dec1"])
        usd0, usd1 = np.ones(n), eth
    sp = np.sqrt(p_raw)
    ticks = np.floor(np.log(p_raw) / math.log(B.TICK_BASE)).astype(int)
    k = rng.uniform(0.2, 3, n)
    return pd.DataFrame({"hour": pd.date_range("2026-01-01", periods=n, freq="h"), "tick": ticks,
                         "sqrt_price": sp, "usd0": usd0, "usd1": usd1,
                         "fee_growth0": g0 * k, "fee_growth1": g1 * k, "lp_fee": 500,
                         "liquidity": 1e30})


@pytest.mark.parametrize("pool", [POOL, POOL_INV])
@pytest.mark.parametrize("width", [0.03, 0.10, 0.30])
def test_paridad_con_el_backtest_al_reproducir_el_historico(pool, width):
    df = _walk(pool=pool)
    h = S.features(pool, df)
    h.liquidity_now = 0                                     # sin dilución, como el backtest
    tl, tu = B._range(int(df["tick"].iloc[0]), width, pool["tick_spacing"])
    rg = S.Rango("x", tl, tu, 0, 0)
    b = B.simulate(pool, df, B.Strategy(width, gas_usd=0.05), capital=5000)
    s = S.simulate(h, S.replay(h), rg, capital=5000, gas=0.05)
    assert float(s.final[0]) == pytest.approx(b.final, rel=1e-9)
    assert float(s.fees[0]) == pytest.approx(b.fees_usd, rel=1e-9)
    assert float(s.in_range[0]) == pytest.approx(b.in_range_pct, rel=1e-12)
    assert s.costs == pytest.approx(b.costs_usd, rel=1e-12)
    assert float(s.final[0] / s.hodl[0] - 1) == pytest.approx(b.vs_hodl_pct, rel=1e-9, abs=1e-12)


def test_bootstrap_neutral_no_tiene_tendencia_y_es_reproducible():
    df = _walk(n=24 * 200, vol=0.003)
    df["sqrt_price"] *= np.exp(np.arange(len(df)) * 1e-4)    # tendencia fuerte al alza en el histórico
    h = S.features(POOL, df)
    p = S.bootstrap(h, 24 * 30, 3000, tendencia="neutral", seed=3)
    drift = np.log(p.sp[:, -1] / p.sp[:, 0]).mean()
    assert abs(drift) < 0.01
    p_hist = S.bootstrap(h, 24 * 30, 3000, tendencia="historica", seed=3)
    assert np.log(p_hist.sp[:, -1] / p_hist.sp[:, 0]).mean() > 0.02
    p2 = S.bootstrap(h, 24 * 30, 3000, tendencia="neutral", seed=3)
    assert np.array_equal(p.sp, p2.sp)
    assert p.sp.shape == (3000, 24 * 30 + 1) and p.q0.shape == (3000, 24 * 30)


def test_comisiones_invariantes_a_la_escala_del_precio():
    """Las mismas horas reutilizadas con el precio a la mitad cobran la misma proporción del capital."""
    df = _walk()
    half = df.copy()
    half["sqrt_price"] /= math.sqrt(2)
    half["usd0"] /= 2
    half["fee_growth0"] *= math.sqrt(2)                      # g0·√P invariante
    half["fee_growth1"] /= math.sqrt(2)                      # g1/√P invariante
    a, b = S.features(POOL, df), S.features(POOL, half)
    a.liquidity_now = b.liquidity_now = 0
    ra, rb = S.parse_rango("±10%", a), S.parse_rango("±10%", b)
    sa = S.simulate(a, S.replay(a), ra, gas=0)
    sb = S.simulate(b, S.replay(b), rb, gas=0)
    assert float(sb.fees[0]) == pytest.approx(float(sa.fees[0]), rel=0.02)


def test_dilucion_reduce_las_comisiones_en_proporcion():
    df = _walk()
    h = S.features(POOL, df)
    rg = S.parse_rango("±10%", h)
    h.liquidity_now = 0
    full = float(S.simulate(h, S.replay(h), rg, gas=0).fees[0])
    s0 = S.simulate(h, S.replay(h), rg, gas=0)
    L = (5000 - s0.costs) / (sum(x * y for x, y in zip(B._amounts(h.df["sqrt_price"].iloc[0], B._sqrt(rg.tl), B._sqrt(rg.tu)),
                                                         (h.df["sqrt_price"].iloc[0] ** 2, 1))) / 1e6)
    h.liquidity_now = L                                      # tanta liquidez como la nuestra → la mitad
    assert float(S.simulate(h, S.replay(h), rg, gas=0).fees[0]) == pytest.approx(full / 2, rel=1e-6)


@pytest.mark.parametrize("pool", [POOL, POOL_INV])
def test_parse_rango_en_precio_y_en_porcentaje(pool):
    h = S.features(pool, _walk(pool=pool))
    p = S.price_now(h)
    assert 1000 < p < 5000                                   # ETH en USDC, sea cual sea el orden de tokens
    r = S.parse_rango("±10%", h)
    assert r.lo <= p * 0.9 <= r.lo * 1.002 and r.hi >= p * 1.1 >= r.hi / 1.002
    r2 = S.parse_rango(f"{p * 0.8:.2f}-{p * 1.2:.2f}", h)
    assert r2.lo == pytest.approx(p * 0.8, rel=2e-3) and r2.hi == pytest.approx(p * 1.2, rel=2e-3)
    r3 = S.parse_rango("-5/+15", h)
    assert r3.lo == pytest.approx(p * 0.95, rel=2e-3) and r3.hi == pytest.approx(p * 1.15, rel=2e-3)
    assert r.tl % 10 == 0 and r.tu % 10 == 0
    with pytest.raises(ValueError):
        S.parse_rango("1900-1900", h)


@pytest.mark.parametrize("pool", [POOL, POOL_INV])
def test_rango_por_percentiles_del_precio_final(pool):
    h = S.features(pool, _walk(pool=pool, n=24 * 120))
    paths = S.bootstrap(h, 24 * 30, 2000, seed=5)
    r = S.parse_rango("P10-P90", h, paths)
    s = S.simulate(h, paths, r, gas=0)
    assert 0.77 <= float(np.mean(s.side == 0)) <= 0.83          # acaba dentro ~80 % (ajuste a ticks: algo más)
    assert r.lo < S.price_now(h) < r.hi
    ancho = S.parse_rango("P5–P95", h, paths)
    assert ancho.lo <= r.lo and ancho.hi >= r.hi
    with pytest.raises(ValueError):
        S.parse_rango("P10-P90", h)                              # sin escenarios no se puede
    with pytest.raises(ValueError):
        S.parse_rango("P0-P90", h, paths)


def test_factor_plazo_corrige_las_comisiones_segun_el_plazo():
    assert S.factor_plazo(30) == pytest.approx(1.0)
    assert S.factor_plazo(7) > 1 > S.factor_plazo(90)
    assert S.factor_plazo(180) == pytest.approx(6 ** -S.EXPONENTE_PLAZO)
    assert S.factor_plazo(1) == S.factor_plazo(7)                # fuera de lo validado, se limita
    assert S.factor_plazo(90, 0) == 1.0
    h = S.features(POOL, _walk(n=24 * 200))
    con = S.bootstrap(h, 24 * 90, 200, ajuste=1.0, nivel_dias=None, seed=2)
    sin = S.bootstrap(h, 24 * 90, 200, ajuste=1.0, nivel_dias=None, seed=2, exponente=0)
    assert con.q0 == pytest.approx(sin.q0 * S.factor_plazo(90))


@pytest.mark.parametrize("pool", [POOL, POOL_INV])
def test_desglose_suma_el_resultado_y_vs_mantener(pool):
    h = S.features(pool, _walk(pool=pool, n=24 * 120))
    paths = S.bootstrap(h, 24 * 30, 500, seed=3)
    s = S.simulate(h, paths, S.parse_rango("±5%", h))
    r = S.resumen(s)
    g = r["desglose"]
    assert g["precio"] + g["perdida_impermanente"] + g["comisiones"] + g["costes"] == pytest.approx(g["total"])
    assert g["total"] == pytest.approx(float(np.mean(s.final - s.capital)))
    vm = g["perdida_impermanente"] + g["comisiones"] + g["costes"]
    assert vm == pytest.approx(float(np.mean(s.final - s.hodl)))
    assert g["perdida_impermanente"] <= 1e-9 and g["comisiones"] > 0 and g["costes"] < 0


def _hist_fiab(dias_hist, tvl, pool=POOL):
    h = S.features(pool, _walk(n=24 * dias_hist))
    h.tvl_now = tvl
    return h


def test_fiabilidad_semaforo():
    alta = S.fiabilidad(_hist_fiab(740, 5e6), 30)
    assert alta["nivel"] == "alta" and alta["a_favor"]
    assert S.fiabilidad(_hist_fiab(400, 5e6), 30)["nivel"] == "alta"          # ≥ 1 año: acertó como con 2
    assert S.fiabilidad(_hist_fiab(250, 5e6), 30)["nivel"] == "media"         # 180–365 días
    assert S.fiabilidad(_hist_fiab(740, 1e6), 30)["nivel"] == "media"         # TVL bajo
    assert S.fiabilidad(_hist_fiab(740, 5e6), 180)["nivel"] == "media"        # plazo largo
    assert S.fiabilidad(_hist_fiab(100, 5e6), 30)["nivel"] == "baja"
    assert S.fiabilidad(_hist_fiab(740, 1e5), 30)["nivel"] == "baja"
    v4 = S.fiabilidad(_hist_fiab(740, None), 30)                             # v4: TVL desconocido, no 0
    assert v4["nivel"] == "media" and any("TVL" in m for m in v4["motivos"])
    h = _hist_fiab(740, 5e6)
    ok = {"dias": 30, "comisiones": 1.05, "cobertura": 0.8, "pruebas": 50}
    assert S.fiabilidad(h, 30, ok)["nivel"] == "alta"
    assert S.fiabilidad(h, 30, {**ok, "comisiones": 0.6})["nivel"] == "media"
    assert S.fiabilidad(h, 30, {**ok, "comisiones": 0.4})["nivel"] == "baja"


def test_calibracion_pool_lee_el_plazo_mas_parecido(tmp_path):
    log = tmp_path / "cal.jsonl"
    pools = lambda r: [{"pool": "X", "red": "base", "pool_id": "0xabc", "pruebas": 9, "comisiones": r, "cobertura": 0.8}]
    rec = {"fecha": "2026-12-01", "plazos": [{"dias": 7, "pools": pools(1.1)}, {"dias": 90, "pools": pools(0.9)}]}
    log.write_text('{"fecha": "viejo", "ratio": 1}\n' + json.dumps(rec) + "\n", encoding="utf-8")
    assert S.calibracion_pool("0xabc", "base", 60, log)["dias"] == 90
    assert S.calibracion_pool("0xabc", "base", 14, log)["comisiones"] == 1.1
    assert S.calibracion_pool("0xdef", "base", 30, log) is None
    assert S.calibracion_pool("0xabc", "base", 30, tmp_path / "no.jsonl") is None


def test_conclusiones_dicen_si_compensa_frente_a_mantener_y_a_aave():
    def rg(texto, vm, vf, en=0.9):
        return {"texto": texto, "vs_mantener": {"p50": vm}, "valor_final": {"p50": vf, "p10": 4500},
                "prob_gana_mantener": 0.6, "prob_perdida": 0.4, "en_rango": en}
    res = {"capital": 5000, "dias": 30, "rangos": [rg("±5%", -50, 5040, 0.4), rg("±20%", -10, 5030)],
           "sin_riesgo": {"nombre": "USDC en Aave base", "valor_final": 5021},
           "fiabilidad": {"nivel": "media", "motivos": ["TVL bajo"]}}
    c = S.conclusiones(res)
    assert "Ningún rango supera a mantener" in c[0] and "±20%" in c[0]
    assert "supera en la mediana a USDC en Aave" in c[1]
    assert any("±5%" in t and "60 %" in t for t in c) and c[-1].startswith("Fiabilidad media")
    res["rangos"] = [rg("±10%", 30, 5010)]
    c = S.conclusiones(res)
    assert "el mejor es ±10%" in c[0] and "más que la mediana" in c[1]
    cola = rg("±5%", -50, 5080)
    cola["desglose"] = {"total": -192, "perdida_impermanente": -340}
    res["rangos"] = [cola]
    assert any(t.startswith("Ojo con ±5%") and "192 $" in t for t in S.conclusiones(res))


def test_barrido_de_anchos_y_mejor_rango():
    h = S.features(POOL, _walk(n=24 * 200))
    paths = S.bootstrap(h, 24 * 30, 400, seed=4)
    curva = S.barrido(h, paths)
    anchos = [r["ancho"] for r in curva]
    assert anchos == sorted(anchos) and len({(r["lo"], r["hi"]) for r in curva}) == len(curva)
    assert min(anchos) >= S.ancho_minimo(h) > 0.05                       # 3 × vol. diaria (≈ 2 %) ≈ 6 %
    assert len(S.barrido(h, paths, min_ancho=0)) > len(curva)
    assert curva[0]["en_rango"] < curva[-1]["en_rango"]                  # más ancho, más tiempo dentro
    m = S.mejor_rango(curva, "media")
    assert m["vs_media"] == max(r["vs_media"] for r in curva)
    assert S.mejor_rango(curva, "mediana")["vs_mediana"] == max(r["vs_mediana"] for r in curva)
    r = S.resumen(S.simulate(h, paths, S.parse_rango(m["texto"], h)))
    g = r["desglose"]
    assert g["total"] - g["precio"] == pytest.approx(m["vs_media"])       # el texto propuesto reproduce el ancho


def test_par_de_agrupa_equivalentes():
    assert S.par_de(POOL) == ("ETH", "USD")
    assert S.par_de(POOL_INV) == ("ETH", "USD")
    assert S.par_de({**POOL, "symbol0": "cbBTC", "symbol1": "USDT"}) == ("BTC", "USD")


def test_comparar_misma_estrategia_en_los_pools_del_par():
    otro = {**POOL, "pool_id": "0x1", "chain": "ethereum", "label": "WETH/USDT 0.3%", "symbol1": "USDT", "tvl": 9e6}
    chico = {**POOL, "pool_id": "0x2", "tvl": 5e4}
    btc = {**POOL, "pool_id": "0x3", "symbol0": "WBTC", "tvl": 9e6}
    v4 = {**POOL, "pool_id": "0x4", "version": "v4", "tvl": None}         # v4: sin TVL, no se descarta
    cand = [{**POOL, "tvl": 5e6}, otro, chico, btc, v4]
    series = {"0x0": _walk(seed=1), "0x1": _walk(seed=1, g0=4e-14, g1=8e-5), "0x4": _walk(seed=2)}
    cargar = lambda p, c, hh: S.features(next(x for x in cand if x["pool_id"] == p), series[p])
    res = S.comparar("0x0", "base", "±10%", dias=14, escenarios=200, cargar=cargar, candidatos=cand)
    assert res["par"] == "ETH/USD"
    assert {f["pool_id"] for f in res["pools"]} == {"0x0", "0x1", "0x4"}  # ni el de poco TVL ni el de BTC
    assert [f["es_este"] for f in res["pools"]].count(True) == 1
    assert res["pools"][0]["rango"]["vs_media"] >= res["pools"][1]["rango"]["vs_media"]
    assert res["pools"][0]["pool_id"] == "0x1"                           # cobra el doble con el mismo precio
    with pytest.raises(ValueError):
        S.comparar("0x9", "base", cargar=cargar, candidatos=cand)


def test_escala_de_volatilidad_reciente_y_por_plazo():
    df = _walk(n=24 * 200, vol=0.004)
    recent = df["hour"] > df["hour"].iloc[-1] - pd.Timedelta(days=30)
    rng = np.random.default_rng(9)
    lp = np.log(df["sqrt_price"].to_numpy() ** 2)
    ret = np.diff(lp)
    ret[recent.to_numpy()[1:]] *= 2                                   # el último mes, el doble de movido
    df["sqrt_price"] = np.sqrt(np.exp(np.concatenate([[lp[0]], lp[0] + np.cumsum(ret)])))
    h = S.features(POOL, df)
    assert 1.5 < h.vol_reciente(30) < 2.0
    assert 1.0 < h.vol_reciente(90) < h.vol_reciente(30)               # 90 días: un mes movido de tres
    assert S.escala_vol(h, 7) == pytest.approx(h.vol_reciente(S.VOL_DIAS))
    assert S.escala_vol(h, 90) == pytest.approx(S.escala_vol(h, 7) * (90 / 7) ** S.EXPONENTE_VOL)
    assert S.escala_vol(h, 180) == S.escala_vol(h, 90)                 # el ensanche se limita a 90 días
    assert S.escala_vol(h, 30, vol_dias=None, exponente=0) == 1.0
    auto = S.bootstrap(h, 24 * 30, 2000, seed=1)
    base = S.bootstrap(h, 24 * 30, 2000, seed=1, escala=1.0)
    ra, rb = np.log(auto.sp[:, -1] / auto.sp[:, 0]), np.log(base.sp[:, -1] / base.sp[:, 0])
    assert ra.std() / rb.std() == pytest.approx(S.escala_vol(h, 30), rel=0.02)
    assert abs(ra.mean()) < 0.01                                       # sigue sin tendencia


def _rg_reco(texto, vf50, vmedia, vm, en=0.9, comis=100, apr=0.2, p10=4400):
    return {"texto": texto, "lo": 1.0, "hi": 2.0, "valor_final": {"p50": vf50, "p10": p10}, "valor_media": vmedia,
            "desglose": {"total": vmedia - 5000, "precio": vmedia - 5000 - vm}, "en_rango": en,
            "comisiones": {"p50": comis}, "apr": apr, "fuera_hoy": False}


def test_recomendacion_desfavorable_cuando_la_media_pierde():
    res = {"capital": 5000, "dias": 30, "par": "BTC/USDC", "nivel_reciente": 0.7, "escala_vol": 1.0,
           "sin_riesgo": {"nombre": "USDC en Aave base", "valor_final": 5017},
           "fiabilidad": {"nivel": "alta", "motivos": []},
           "mejor_ancho": {"texto": "±70%", "vs_media": -13, "es_el_mas_ancho": True},
           "rangos": [_rg_reco("±5%", 5082, 4910, -100, en=0.51, comis=101, apr=0.25),
                      _rg_reco("±20%", 5045, 4964, -42, comis=57, apr=0.14)]}
    r = S.recomendacion(res)
    assert r["veredicto"] == "desfavorable" and "no abriría" in r["texto"] and "64 $" not in r["texto"]
    assert "90 $" in r["texto"]                                           # 5.000 − 4.910 de media
    assert any("guárdalo" in t and "BTC" in t for t in r["hacer"])
    assert any("USDC en Aave base" in t for t in r["hacer"])
    assert any(t.startswith("Si aun así") and "±20%" in t for t in r["hacer"])
    assert any(t.startswith("No uses ±5%") for t in r["no_hacer"])
    assert any("No elijas por el APR" in t for t in r["no_hacer"])
    assert any("Ni el rango más ancho" in t for t in r["mejorar"]) and any("70 %" in t for t in r["mejorar"])
    assert r["nota"]


def test_recomendacion_favorable_cuando_gana_de_media_y_al_sin_riesgo():
    res = {"capital": 5000, "dias": 30, "par": "ETH/USDC", "nivel_reciente": 1.1, "escala_vol": 1.0,
           "sin_riesgo": {"nombre": "USDC en Aave base", "valor_final": 5020},
           "fiabilidad": {"nivel": "media", "motivos": ["TVL bajo"]},
           "mejor_ancho": {"texto": "±30%", "vs_media": 70, "es_el_mas_ancho": False},
           "rangos": [_rg_reco("±10%", 5120, 5060, 40, p10=4300), _rg_reco("±20%", 5080, 5030, 20)]}
    r = S.recomendacion(res)
    assert r["veredicto"] == "favorable" and "±10%" in r["texto"]
    assert S.AVISO_FAVORABLE in r["hacer"]                      # I1: el «compensa» lleva su advertencia
    assert any("700 $" in t for t in r["hacer"])                          # pérdida del escenario malo
    assert any("Fiabilidad" in t or "fiabilidad media" in t for t in r["no_hacer"])
    assert any("Prueba ±30%" in t for t in r["mejorar"])


def _etapa(nivel, etapa, transicion=""):
    return {"par": "ETH/USDC", "marco": "1M", "marco_label": "mensual", "etapa": etapa, "nombre": "Avance",
            "transicion": transicion, "nivel": nivel, "motivos": []}


def test_recomendacion_tiene_en_cuenta_la_etapa():
    base = {"capital": 5000, "dias": 30, "par": "ETH/USDC", "nivel_reciente": 1.0, "escala_vol": 1.0,
            "sin_riesgo": {"nombre": "USDC en Aave base", "valor_final": 5020},
            "fiabilidad": {"nivel": "alta", "motivos": []},
            "mejor_ancho": {"texto": "±30%", "vs_media": 50, "es_el_mas_ancho": False},
            "rangos": [_rg_reco("±10%", 5120, 5060, 40, p10=4300)]}
    r = S.recomendacion(base | {"etapa": _etapa("precaución", 2)})
    assert r["veredicto"] == "favorable"
    assert any("etapa 2" in t and "70 %" in t for t in r["no_hacer"])
    assert any("asimétrico" in t for t in r["mejorar"]) and any(t.startswith("Ojo") for t in r["hacer"])
    r = S.recomendacion(base | {"etapa": _etapa("apta", 1)})
    assert any("La etapa acompaña" in t for t in r["hacer"]) and not any("etapa 2" in t for t in r["no_hacer"])
    r = S.recomendacion(base | {"etapa": {"nivel": "sin datos", "motivos": []}})
    assert any("/pool" in t for t in r["mejorar"])
    r = S.recomendacion(base | {"etapa": None})
    assert not any("etapa" in t.lower() for t in r["no_hacer"] + r["mejorar"])


def _timing(zona, d):
    return {"par": "ETH/USDC", "marco": "1w", "marco_label": "semanal", "zona": zona, "abrir": zona != "lejos",
            "dist_atr": d, "banda": [1662.0, 2770.0], "texto": f"{zona} de la SMA20 (2.216; {d} ATR)"}


def test_recomendacion_lejos_de_la_media_de_20_pasa_a_vigilar():
    base = {"capital": 5000, "dias": 7, "par": "ETH/USDC", "nivel_reciente": 1.0, "escala_vol": 1.0,
            "sin_riesgo": {"nombre": "USDC en Aave base", "valor_final": 5004},
            "fiabilidad": {"nivel": "alta", "motivos": []}, "rangos": [_rg_reco("±10%", 5120, 5060, 40, p10=4300)]}
    r = S.recomendacion(base | {"timing": _timing("lejos", -2.1)})
    assert r["veredicto"] == "vigilar" and r["texto"].startswith("Espera") and "+40 $" in r["texto"]
    assert "1.662,00" in r["hacer"][0] and "2.770,00" in r["hacer"][0]
    assert not any(t.startswith(("Abre", "Vigílala")) for t in r["hacer"])
    assert any(t.startswith("No abras todavía") for t in r["no_hacer"])
    for zona, d in (("cerca", 0.3), ("intermedio", -1.4)):
        r = S.recomendacion(base | {"timing": _timing(zona, d)})
        assert r["veredicto"] == "favorable" and any(t.startswith("La media de 20 lo permite") for t in r["hacer"])
        assert not any("No abras todavía" in t for t in r["no_hacer"])
    r = S.recomendacion(base | {"timing": {"par": "X/USDC", "zona": "sin datos", "motivo": "m"}})
    assert r["veredicto"] == "favorable" and any("media de 20" in t for t in r["mejorar"])
    # si los números ya no salen, sigue siendo desfavorable, con el aviso
    malo = base | {"rangos": [_rg_reco("±10%", 4900, 4900, -60)], "timing": _timing("lejos", -2.1)}
    r = S.recomendacion(malo)
    assert r["veredicto"] == "desfavorable" and any(t.startswith("No abras todavía") for t in r["no_hacer"])


def test_timing_del_par_mide_el_marco_y_rechaza_otro_activo(monkeypatch):
    from types import SimpleNamespace as NS
    df = pd.DataFrame({k: [100.0] * 30 for k in ("open", "close")} | {"high": [105.0] * 30, "low": [95.0] * 30})
    r = NS(status="ok", candles=df, history=None)
    def par(precio, quote="USDC"):
        a = NS(last_price=precio, timeframes={"1w": r, "1M": NS(status="error", candles=None)})
        monkeypatch.setattr(S, "_analisis_par", lambda pool: ("ETH", quote, a))
    par(79.0)                                                     # SMA20 100, ATR 10
    t = S.timing_del_par(POOL, 7, 79.5)
    assert t["zona"] == "lejos" and not t["abrir"] and t["dist_atr"] == pytest.approx(-2.1)
    assert t["banda"] == pytest.approx([80, 120]) and t["marco_label"] == "semanal"
    par(90.0)
    assert S.timing_del_par(POOL, 7, 90)["zona"] == "intermedio"  # a 1 ATR
    assert S.timing_del_par(POOL, 30, 90)["zona"] == "sin datos"  # sin velas mensuales
    assert "no cuadra" in S.timing_del_par(POOL, 7, 45)["motivo"]
    assert "no cuadra" in S.timing_del_par(POOL, 7, 1 / 90)["motivo"]           # con dólares no vale al revés
    viejo = df.set_index(pd.date_range("2020-01-01", periods=30, tz="UTC"))
    a = NS(last_price=79.0, timeframes={"1w": r, "1d": NS(status="ok", candles=viejo)})
    monkeypatch.setattr(S, "_analisis_par", lambda pool: ("UNI", "ETH", a))
    assert "dejó de cotizar" in S.timing_del_par(POOL, 7, 79.0)["motivo"]       # par retirado del exchange
    par(90.0, "BTC")
    assert S.timing_del_par(POOL, 7, 1 / 90)["zona"] == "intermedio"            # par cruzado mostrado al revés
    monkeypatch.setattr(S, "_analisis_par", lambda pool: ("X", "USDC", OSError("sin red")))
    assert S.timing_del_par(POOL, 7)["zona"] == "sin datos"
    monkeypatch.setattr(S, "_analisis_par", lambda pool: None)
    assert S.timing_del_par(POOL, 7) is None


def test_marco_y_par_de_estables_sin_etapa():
    assert S.marco_para(7) == S.marco_para(14) == "1w" and S.marco_para(30) == S.marco_para(180) == "1M"
    assert S.etapa_del_par({**POOL, "symbol0": "USDC", "symbol1": "USDT"}, 30) is None   # sin red


def test_run_devuelve_media_y_recomendacion(monkeypatch):
    h = S.features(POOL, _walk(n=24 * 200))
    monkeypatch.setattr(S, "referencia_sin_riesgo", lambda chain: None)
    monkeypatch.setattr(S, "calibracion_pool", lambda *a, **k: None)
    monkeypatch.setattr(S, "etapa_del_par", lambda pool, dias: None)       # sin red
    monkeypatch.setattr(S, "timing_del_par", lambda pool, dias, precio=None: None)
    monkeypatch.setattr(S, "aave_hoy", lambda pool: dict(AV))               # sin MetaProDB
    d = S.run("x", "base", ["±5%", "±20%"], dias=14, escenarios=200, h=h)
    for r in d["rangos"]:
        assert r["valor_media"] == pytest.approx(5000 + r["desglose"]["total"])
    assert d["recomendacion"]["veredicto"] in ("favorable", "desfavorable") and d["mejor_ancho"]["texto"]
    assert [f["cobertura"] for f in d["cobertura"]["rangos"][0]["filas"]] == list(S.COBERTURAS)
    assert [x["regla"] for x in d["salida"]["rangos"][0]["reglas"]] == list(S.SALIDAS)
    json.dumps(d)                                                           # la pantalla lo recibe en JSON


def test_side_en_precio_mostrado_para_pool_invertido():
    df = _walk(pool=POOL_INV, n=200, vol=0.0)
    h = S.features(POOL_INV, df)
    p = S.price_now(h)
    rg = S.parse_rango(f"{p * 0.5:.2f}-{p * 0.8:.2f}", h)    # rango por debajo del precio actual
    s = S.simulate(h, S.replay(h), rg, gas=0)
    assert int(s.side[0]) == 1                               # el precio acaba POR ENCIMA del rango


def test_nivel_reciente_reescala_las_comisiones_de_los_escenarios():
    df = _walk(n=24 * 360, vol=0.002)
    recent = df["hour"] > df["hour"].iloc[-1] - pd.Timedelta(days=90)
    df.loc[recent, ["fee_growth0", "fee_growth1"]] *= 0.5        # las comisiones han caído a la mitad
    h = S.features(POOL, df)
    k = h.nivel(90)
    assert 0.5 < k < 0.7                                         # mitad frente a la media del año
    assert h.nivel(None) == 1.0
    con = S.bootstrap(h, 24 * 30, 500, ajuste=1.0, nivel_dias=90, seed=1)
    sin = S.bootstrap(h, 24 * 30, 500, ajuste=1.0, nivel_dias=None, seed=1)
    ef = h.nivel_efectivo(90, 30)["factor"]                      # a 30 días, la media exponencial de 14 d
    assert 0.45 < ef / S.RECORTE_AJUSTE < 0.6
    assert con.q1 == pytest.approx(sin.q1 * ef)
    assert np.array_equal(con.sp, sin.sp)                        # el precio no cambia


def test_nivel_adaptativo_tras_un_pico_de_comisiones():
    df = _walk(n=24 * 360, vol=0.002)
    semana = df["hour"] > df["hour"].iloc[-1] - pd.Timedelta(days=7)
    df.loc[semana, ["fee_growth0", "fee_growth1"]] *= 5          # una semana cobrando 5 veces lo normal
    h = S.features(POOL, df)
    n90, n30, n7 = h.nivel(90), h.nivel(30), h.nivel(7)
    assert n7 / n90 > S.PICO_RATIO
    ew = h.nivel_ewma() * S.RECORTE_AJUSTE
    assert n90 < ew < n7                                         # reacciona al pico sin anualizar la semana
    corto = h.nivel_efectivo(90, 7)
    assert corto["factor"] == pytest.approx(ew) and corto["pico"] > S.PICO_RATIO and "exponencial" in corto["ventana"]
    assert h.nivel_efectivo(90, 30)["factor"] == pytest.approx(ew)                         # hasta 30 días
    assert h.nivel_efectivo(90, 60)["factor"] == pytest.approx(math.sqrt(n30 * n90))       # más allá, la regla del pico
    assert h.nivel_efectivo(90, 180) == {"factor": n90, "ventana": "90 d", "pico": None}   # fuera de lo medido
    assert h.nivel_efectivo(30, 7) == {"factor": n30, "ventana": "30 d", "pico": None}      # ventana elegida: se respeta
    con = S.bootstrap(h, 24 * 7, 200, ajuste=1.0, seed=1)
    sin = S.bootstrap(h, 24 * 7, 200, ajuste=1.0, nivel_dias=None, seed=1)
    assert con.q1 == pytest.approx(sin.q1 * ew)


def test_nivel_exponencial_no_salta_cuando_el_pico_sale_de_la_semana():
    df = _walk(n=24 * 360, vol=0.002)
    t = df["hour"].iloc[-1]
    dia = (df["hour"] > t - pd.Timedelta(days=8)) & (df["hour"] <= t - pd.Timedelta(days=7) + pd.Timedelta(hours=-12))
    df.loc[dia, ["fee_growth0", "fee_growth1"]] *= 30            # medio día de desplome justo al borde de la semana
    antes = S.features(POOL, df.iloc[:-24]).nivel_efectivo(90, 7)["factor"]
    despues = S.features(POOL, df).nivel_efectivo(90, 7)["factor"]
    assert abs(math.log(despues / antes)) < math.log(1.3)        # un día después, menos de un 30 % de cambio


def test_nivel_exponencial_recorta_los_dias_de_pico():
    df = _walk(n=24 * 360, vol=0.002)
    base = S.features(POOL, df.copy()).nivel_ewma()
    t = df["hour"].iloc[-1]
    dias = (df["hour"] > t - pd.Timedelta(days=11)) & (df["hour"] <= t - pd.Timedelta(days=8))
    df.loc[dias, ["fee_growth0", "fee_growth1"]] *= 30           # tres días cobrando 30 veces lo normal
    h = S.features(POOL, df)
    sin, con = h.nivel_ewma(recorte=None), h.nivel_ewma()
    assert sin > 2 * base                                        # sin recorte, el pico arrastra la media
    assert con < 1.5 * base                                      # con recorte, cada día cuenta como mucho 7 × mediana
    y = np.ones(24 * 40)
    y[-24:] = 100
    r = S.recortar_dias(y)
    assert r[-24:].sum() == pytest.approx(S.RECORTE_DIA * 24) and np.array_equal(r[:-24], y[:-24])


def test_sin_pico_el_nivel_es_la_media_exponencial():
    h = S.features(POOL, _walk(n=24 * 360, vol=0.002))
    assert h.nivel_efectivo(90, 7) == {"factor": pytest.approx(h.nivel_ewma() * S.RECORTE_AJUSTE),
                                       "ventana": "media exponencial 14 d", "pico": None}
    assert h.nivel_efectivo(90, 60) == {"factor": h.nivel(90), "ventana": "90 d", "pico": None}


# --- reajuste ---------------------------------------------------------------------------------

@pytest.mark.parametrize("pool", [POOL, POOL_INV])
@pytest.mark.parametrize("espera", [0, 24])
def test_reajuste_cerca_del_backtest_al_reproducir_el_historico(pool, espera):
    df = _walk(pool=pool, vol=0.006, g0=1e-20, g1=1e-12)      # comisiones pequeñas: se mide la mecánica
    h = S.features(pool, df)
    h.liquidity_now = 0
    tl, tu = B._range(int(df["tick"].iloc[0]), 0.03, pool["tick_spacing"])
    rg = S.Rango("x", tl, tu, 0, 0)
    b = B.simulate(pool, df, B.Strategy(0.03, "fuera", espera, gas_usd=0.05), capital=5000)
    s = S.simulate_reajuste(h, S.replay(h), rg, espera, 5000, gas=0.05, diluir=False)
    assert b.rebalances > 0
    assert abs(float(s.reajustes[0]) - b.rebalances) <= max(1, 0.1 * b.rebalances)
    assert float(s.final[0]) == pytest.approx(b.final, rel=0.02)   # el backtest mira el tick; esto, √precio
    assert float(s.costes_reajuste[0]) > 0.05 * s.reajustes[0] - 1e-9     # al menos el gas de cada uno


def test_reajuste_nunca_es_el_rango_fijo():
    df = _walk()
    h = S.features(POOL, df)
    paths = S.bootstrap(h, 24 * 10, 50)
    rg = S.parse_rango("5", h)
    a, b = S.simulate(h, paths, rg), S.simulate_reajuste(h, paths, rg, None)
    assert np.allclose(a.final, b.final) and not b.reajustes.any()


def test_reajustar_pasa_mas_tiempo_en_rango_y_tabla_de_reglas():
    df = _walk(vol=0.006)
    h = S.features(POOL, df)
    paths = S.bootstrap(h, 24 * 20, 100)
    rg = S.parse_rango("3", h)
    t = {r["regla"]: r for r in S.reajustes(h, paths, rg)}
    assert list(t) == list(S.REGLAS)
    assert t["nunca"]["reajustes"] == 0
    assert t["al salirse"]["reajustes"] >= t["fuera 24 h"]["reajustes"] >= t["fuera 72 h"]["reajustes"] > 0
    assert t["al salirse"]["en_rango"] > t["nunca"]["en_rango"]
    assert t["al salirse"]["coste_reajustes"] > 0


def _rj(mejor, dif_al, dif_72):
    reglas = [{"regla": "nunca", "espera_h": None, "dif_media": 0.0, "reajustes": 0.0, "coste_reajustes": 0.0},
              {"regla": "al salirse", "espera_h": 0, "dif_media": dif_al, "reajustes": 6.7, "coste_reajustes": 8.0},
              {"regla": "fuera 72 h", "espera_h": 72, "dif_media": dif_72, "reajustes": 1.3, "coste_reajustes": 2.0}]
    return {"rangos": [{"texto": "±10%", "reglas": reglas, "mejor": mejor}], "validado": True}


def test_recomendacion_habla_del_reajuste():
    base = {"capital": 5000, "dias": 30, "par": "ETH/USDC", "nivel_reciente": 1.0, "escala_vol": 1.0,
            "sin_riesgo": {"nombre": "USDC en Aave base", "valor_final": 5020},
            "fiabilidad": {"nivel": "alta", "motivos": []},
            "mejor_ancho": {"texto": "±30%", "vs_media": 50, "es_el_mas_ancho": False},
            "rangos": [_rg_reco("±10%", 5120, 5060, 40, p10=4300)]}
    r = S.recomendacion(base | {"reajuste": _rj("nunca", -64, -8)})
    assert any("No persigas el precio" in t and "pierde de media 64 $" in t and "6,7" in t for t in r["no_hacer"])
    r = S.recomendacion(base | {"reajuste": _rj("fuera 72 h", -64, 40)})
    assert any("«fuera 72 h»" in t and "+40 $" in t for t in r["mejorar"])
    r = S.recomendacion(base | {"reajuste": _rj("fuera 72 h", -64, 40) | {"validado": False}})
    assert any("no está validada" in t for t in r["mejorar"])


# --- estrés -----------------------------------------------------------------------------------

@pytest.mark.parametrize("pool", [POOL, POOL_INV])
def test_estres_casos_fijos_y_peor_tramo(pool):
    df = _walk(pool=pool, n=24 * 60, g0=1e-20, g1=1e-12)
    h = S.features(pool, df)
    p = S.price_now(h)
    r = S.estres(h, 10, [S.parse_rango("10", h), S.parse_rango("25", h)])
    a, b = r["rangos"]
    c = {x["caso"]: x for x in a["casos"]}
    assert c["Cae 30 %"]["precio_final"] == pytest.approx(0.7 * p, rel=1e-6)
    assert c["Sube 30 %"]["precio_final"] == pytest.approx(1.3 * p, rel=1e-6)
    assert c["Latigazo −20 %"]["precio_final"] == pytest.approx(p, rel=1e-6)
    assert c["Cae 30 %"]["sale_precio"] == pytest.approx(a["lo"], rel=0.01)       # sale por abajo, por el borde
    assert c["Sube 30 %"]["sale_precio"] == pytest.approx(a["hi"], rel=0.01)
    assert c["Cae 30 %"]["vs_mantener"] < 0 and c["Cae 30 %"]["resultado"] < c["Cae 30 %"]["vs_mantener"]
    peor = next(x for x in a["casos"] if x["real"])
    assert peor["movimiento"] < 0 and "peor tramo" in peor["descripcion"]
    assert {x["caso"]: x for x in b["casos"]}["Latigazo −20 %"]["sale_dia"] is None   # ±25 % aguanta el −20 %
    assert a["bordes"]["abajo"]["precio"] == pytest.approx(a["lo"]) and a["bordes"]["arriba"]["precio"] == pytest.approx(a["hi"])
    assert a["bordes"]["abajo"]["resultado"] < 0 < a["bordes"]["arriba"]["resultado"]


def test_estres_igual_en_los_dos_sentidos_del_par():
    rs = []
    for pool in (POOL, POOL_INV):
        h = S.features(pool, _walk(pool=pool, n=24 * 60, g0=1e-20, g1=1e-12))
        rs.append(S.estres(h, 10, [S.parse_rango("10", h)])["rangos"][0])
    for x, y in zip(rs[0]["casos"][:3], rs[1]["casos"][:3]):
        assert x["resultado"] == pytest.approx(y["resultado"], rel=0.03, abs=15)
    assert rs[0]["bordes"]["abajo"]["valor"] == pytest.approx(rs[1]["bordes"]["abajo"]["valor"], rel=0.01)


def test_recomendacion_da_la_salida_con_el_estres():
    est = {"rangos": [{"texto": "±10%", "bordes": {"abajo": {"precio": 1522, "valor": 4626, "resultado": -374},
                                                    "arriba": {"precio": 1861, "valor": 5115, "resultado": 115}},
                       "casos": [{"caso": "Cae 30 %", "resultado": -1344, "vs_mantener": -632, "real": False},
                                 {"caso": "Peor tramo real (30 d)", "resultado": -2105, "real": True,
                                  "movimiento": -0.45, "desde": "2026-01-07"}]}]}
    base = {"capital": 5000, "dias": 30, "par": "ETH/USDC", "nivel_reciente": 1.0, "escala_vol": 1.0,
            "sin_riesgo": {"nombre": "USDC en Aave base", "valor_final": 5020},
            "fiabilidad": {"nivel": "alta", "motivos": []},
            "mejor_ancho": {"texto": "±30%", "vs_media": 50, "es_el_mas_ancho": False},
            "rangos": [_rg_reco("±10%", 5120, 5060, 40, p10=4300)], "estres": est}
    r = S.recomendacion(base)
    t = next(x for x in r["hacer"] if "Ten clara tu salida" in x)
    assert "1.522" in t and "−374 $" in t.replace("-", "−") and "cae un 30 %" in t and "−45 %" in t and "07-01-2026" in t


def test_recomendacion_par_sin_estable_decide_por_lo_que_anade_el_pool():
    """cbBTC/WBTC: el total lo mueve el precio de BTC; «compensa» solo si lo que añade el pool supera lo que
    rendirían los tokens sin pool y la referencia sin riesgo. Y los textos hablan del par, sin «cae un 30 %»."""
    est = {"rangos": [{"texto": "±0.2%", "bordes": {"abajo": {"precio": 0.9997, "valor": 4987, "resultado": -13},
                                                     "arriba": {"precio": 1.0038, "valor": 5010, "resultado": 10}},
                       "casos": [{"caso": "Cae 30 %", "resultado": -1502, "vs_mantener": -739, "real": False},
                                 {"caso": "Peor tramo real (30 d)", "resultado": -1205, "real": True,
                                  "movimiento": -0.001, "desde": "2025-10-22"}]}]}
    base = {"capital": 5000, "dias": 30, "par": "BTC/BTC", "pool": {"label": "cbBTC/WBTC 0.01%"},
            "nivel_reciente": 1.0, "escala_vol": 1.0, "sin_riesgo": {"nombre": "USDC en Aave", "valor_final": 5013},
            "fiabilidad": {"nivel": "alta", "motivos": []},
            "mejor_ancho": {"texto": "±0.2%", "vs_media": 1, "es_el_mas_ancho": False},
            "rangos": [_rg_reco("±0.2%", 5004, 5035, 1, p10=4284)], "estres": est,
            "plan": {"rendir": {"vs_mantener": 0.0}}}
    r = S.recomendacion(base)
    assert r["veredicto"] == "desfavorable" and "cbBTC/WBTC" in r["texto"] and "no supera" in r["texto"]
    t = next(x for x in r["mejorar"] if "ten clara tu salida" in x)
    assert "cbBTC/WBTC baja a" in t and "cae un 30 %" not in t and "peor tramo real" in t
    # con un pool que sí añade más que el listón, compensa y lo dice en esos términos
    base["rangos"] = [_rg_reco("±0.2%", 5004, 5060, 40, p10=4284)]
    r = S.recomendacion(base)
    assert r["veredicto"] == "favorable" and "añade +40 $" in r["texto"] and "depende sobre todo del precio" in r["texto"]


def test_plan_prueba_anchos_estrechos_solo_si_el_pool_lo_permite():
    from etapas import plan as PL
    assert min(PL.ANCHOS_PLAN) < 0.01
    h = S.features(POOL, _walk(n=24 * 60, g0=1e-20, g1=1e-12))
    mn = S.ancho_minimo(h)
    assert all(w >= mn for w, _, _ in PL.candidatos(h, False))


# --- regla de salida (stop) -------------------------------------------------------------------

@pytest.mark.parametrize("pool", [POOL, POOL_INV])
def test_stop_vende_en_el_borde_si_cae_y_no_salta_si_sube(pool):
    h = S.features(pool, _walk(pool=pool, n=24 * 60, g0=1e-20, g1=1e-12))
    paths, info = S._paths_estres(h, 24 * 10, 1.0)
    j = {x["caso"]: i for i, x in enumerate(info)}
    rg = S.parse_rango("10", h)
    sin = S.simulate(h, paths, rg, 5000, 0.05)
    s0 = S.simulate_salida(h, paths, rg, None, 5000, 0.05)
    assert np.array_equal(s0.final, sin.final) and not s0.reajustes.any()
    st = S.simulate_salida(h, paths, rg, 0.0, 5000, 0.05)
    borde = S.estres(h, 10, [rg])["rangos"][0]["bordes"]["abajo"]["valor"]
    cae, sube = j["Cae 30 %"], j["Sube 30 %"]
    assert st.reajustes[cae] == 1 and st.reajustes[sube] == 0
    assert st.final[cae] == pytest.approx(borde * (1 - h.swap_fee), rel=0.01)      # vendido al cruzar el borde
    assert st.final[cae] > sin.final[cae] + 500                                    # se ahorra el resto de la caída
    assert st.final[sube] == sin.final[sube]
    st10 = S.simulate_salida(h, paths, rg, 0.10, 5000, 0.05)
    assert st10.final[cae] == pytest.approx(st.final[cae] * 0.9, rel=0.02)          # 10 % más abajo


def test_tras_el_stop_los_dolares_rinden_el_apy():
    h = S.features(POOL, _walk(n=24 * 60, g0=1e-20, g1=1e-12))
    paths, info = S._paths_estres(h, 24 * 10, 1.0)
    cae = [x["caso"] for x in info].index("Cae 30 %")
    rg = S.parse_rango("10", h)
    a, b = S.simulate_salida(h, paths, rg, 0.0, 5000, 0.05), S.simulate_salida(h, paths, rg, 0.0, 5000, 0.05, apy=0.05)
    salto = a.reajustes == 1
    assert (b.final[salto] > a.final[salto]).all() and np.array_equal(b.final[~salto], a.final[~salto])
    assert b.final[cae] / a.final[cae] < 1.05 ** (10 / 365) + 1e-9           # como mucho el plazo entero


def test_comparar_salidas_sugiere_un_stop_que_sube_el_p10():
    h = S.features(POOL, _walk(n=24 * 200, vol=0.006, g0=1e-20, g1=1e-12))
    paths = S.bootstrap(h, 24 * 30, 400)
    r = S.comparar_salidas(h, 30, [S.parse_rango("5", h)], paths, 5000, 0.05)
    it = r["rangos"][0]
    assert [x["regla"] for x in it["reglas"]] == list(S.SALIDAS) and r["validado"]
    assert it["reglas"][0]["precio"] is None and it["reglas"][1]["precio"] == pytest.approx(S.parse_rango("5", h).lo)
    assert it["reglas"][1]["prob_salta"] > it["reglas"][3]["prob_salta"] > 0
    if it["sugerido"]:
        sg = next(x for x in it["reglas"] if x["regla"] == it["sugerido"])
        assert sg["valor_p10"] >= it["reglas"][0]["valor_p10"] + 100 and sg["dif_media"] >= -50


def test_recomendacion_menciona_el_stop_sugerido():
    est = {"rangos": [{"texto": "±10%", "bordes": {"abajo": {"precio": 1522, "valor": 4626, "resultado": -374},
                                                    "arriba": {"precio": 1861, "valor": 5115, "resultado": 115}},
                       "casos": []}]}
    fila = lambda regla, x, p10, dif, prec: {"regla": regla, "x": x, "precio": prec, "valor_p10": p10,
                                              "dif_media": dif, "prob_salta": 0.46}
    sal = {"rangos": [{"texto": "±10%", "sugerido": "al salirse por abajo",
                       "reglas": [fila("sin stop", None, 4168, 0, None), fila("al salirse por abajo", 0.0, 4606, -30, 1522)]}]}
    base = {"capital": 5000, "dias": 30, "par": "ETH/USDC", "nivel_reciente": 1.0, "escala_vol": 1.0,
            "sin_riesgo": {"nombre": "USDC en Aave base", "valor_final": 5020},
            "fiabilidad": {"nivel": "alta", "motivos": []},
            "mejor_ancho": {"texto": "±30%", "vs_media": 50, "es_el_mas_ancho": False},
            "rangos": [_rg_reco("±10%", 5120, 5060, 40, p10=4300)], "estres": est, "salida": sal}
    t = next(x for x in S.recomendacion(base)["hacer"] if "Ten clara tu salida" in x)
    assert "stop al salirse por abajo" in t and "4.168 $" in t and "4.606 $" in t and "46 %" in t
    sal["rangos"][0]["sugerido"] = None
    t = next(x for x in S.recomendacion(base)["hacer"] if "Ten clara tu salida" in x)
    assert "stop automático apenas mejora" in t


# --- cobertura con Aave -----------------------------------------------------------------------

AV = {"estable": "USDC", "activo": "WETH", "apy_garantia": 0.04, "apy_prestamo": 0.02, "umbral": 0.78, "bonus": 0.05,
      "ltv": 0.0, "hora": "2026-11-24 15:00:00", "asset_token0": True, "disponible": False,
      "motivos": ["USDC tiene LTV 0 en Aave base"]}


def test_cobertura_reduce_el_riesgo_de_precio_y_no_cubrir_es_el_pool(monkeypatch):
    monkeypatch.setattr(S, "aave_hoy", lambda pool: dict(AV))
    h = S.features(POOL, _walk(n=24 * 60, vol=0.004, g0=1e-20, g1=1e-12))
    paths = S.bootstrap(h, 24 * 10, 300)
    rg = S.parse_rango("10", h)
    ep, ei = S._paths_estres(h, 24 * 10, 1.0)
    r = S.cobertura(h, 10, [rg], paths, 5000, 0.05, ep, ei)
    assert r["hf"] >= S.HF_COBERTURA
    f0, fm, f1 = r["rangos"][0]["filas"]
    sin = S.simulate(h, paths, rg, 5000, 0.05)
    assert f0["valor_media"] == pytest.approx(float(np.mean(sin.final))) and f0["deuda"] == 0
    assert f1["en_pool"] < fm["en_pool"] < f0["en_pool"] and f1["deuda"] > fm["deuda"] > 0
    assert f1["valor_p90"] - f1["valor_p10"] < fm["valor_p90"] - fm["valor_p10"] < f0["valor_p90"] - f0["valor_p10"]
    cae = lambda f: next(e["resultado"] for e in f["estres"] if e["caso"] == "Cae 30 %")
    assert cae(f1) > cae(fm) > cae(f0)
    # el capital cuadra al abrir: garantía + lo que va al pool sin préstamo = capital
    assert f1["deposito"] + f1["en_pool"] - f1["deuda"] == pytest.approx(5000)


def test_cobertura_liquida_si_el_activo_sube_mucho():
    h = S.features(POOL, _walk(n=24 * 60, g0=1e-20, g1=1e-12))
    ep, ei = S._paths_estres(h, 24 * 10, 1.0)
    r = S._cubierta(h, ep, S.parse_rango("10", h), 1.0, 5000, 0.05, AV, 1.2)   # HF 1,2 y el activo +30 %
    i = [x["caso"] for x in ei].index("Sube 30 %")
    assert bool(r["liquidada"][i]) and r["perdida_liq"][i] > 0
    assert not bool(r["liquidada"][[x["caso"] for x in ei].index("Cae 30 %")])


def test_cobertura_no_aplica_a_pares_sin_estable():
    assert S.aave_hoy({**POOL, "symbol1": "WBTC"}) is None


def test_recomendacion_habla_de_la_cobertura_y_de_que_hoy_no_se_puede():
    filas = [{"cobertura": 0.0, "valor_media": 4891, "valor_p10": 4169, "vs_sin_cubrir": 0, "vs_sin_riesgo": -126,
              "prob_liquidacion": 0.0, "estres": [{"caso": "Cae 30 %", "resultado": -1344}]},
             {"cobertura": 1.0, "valor_media": 4935, "valor_p10": 4686, "vs_sin_cubrir": 44, "vs_sin_riesgo": -82,
              "prob_liquidacion": 0.0, "estres": [{"caso": "Cae 30 %", "resultado": -352}]}]
    base = {"capital": 5000, "dias": 30, "par": "ETH/USDC", "nivel_reciente": 1.0, "escala_vol": 1.0,
            "sin_riesgo": {"nombre": "USDC en Aave base", "valor_final": 5020},
            "fiabilidad": {"nivel": "alta", "motivos": []},
            "mejor_ancho": {"texto": "±30%", "vs_media": 50, "es_el_mas_ancho": False},
            "rangos": [_rg_reco("±10%", 5120, 5060, 40, p10=4300)],
            "cobertura": {"aave": AV, "hf": 2.0, "rangos": [{"texto": "±10%", "filas": filas}]}}
    t = next(x for x in S.recomendacion(base)["mejorar"] if "Cubrir" in x or "cubrir" in x)
    assert t.startswith("Hoy no se puede: USDC tiene LTV 0") and "+44 $" in t and "−831 $" in t.replace("-", "−")
    assert "de −1.344 $ a −352 $" in t.replace("-", "−")


def test_picos_de_comisiones_se_quitan_en_pools_concentrados(monkeypatch):
    df = _walk(n=24 * 400, g0=1e-20, g1=1e-12)
    df["tvl_usd"] = 5e6
    h = S.features(POOL, df)
    assert h.picos_quitados == 0 and h.concentracion() < 0.05
    assert S.fiabilidad(h, 30, revert=None)["nivel"] == "alta"
    df.loc[df.index[[100, 2000, 5000]], "fee_growth1"] *= 1e5               # tres horas con comisiones disparadas
    h2 = S.features(POOL, df)
    assert h2.picos_quitados == 3 and h2.concentracion_bruta > S.MAX_CONCENTRACION
    assert h2.concentracion() < 0.05 and np.allclose((h2.q0 + h2.q1).sum(), (h.q0 + h.q1).sum(), rtol=0.01)
    f = S.fiabilidad(h2, 30, revert=None)
    assert f["nivel"] == "media" and any("comisiones fantasma" in m for m in f["motivos"])


def test_fiabilidad_con_el_contraste_de_revert():
    df = _walk(n=24 * 400, g0=1e-20, g1=1e-12)
    df["tvl_usd"] = 5e6
    h = S.features(POOL, df)
    nivel = lambda r: S.fiabilidad(h, 30, revert={"ratio": r})
    assert nivel(0.9)["nivel"] == "alta" and "×0,90" in nivel(0.9)["a_favor"][0]
    assert nivel(1.6)["nivel"] == "media" and nivel(0.6)["nivel"] == "media"
    assert nivel(3.0)["nivel"] == "baja" and "no son fiables" in nivel(3.0)["motivos"][0]
    # H3: cuadra en el año pero no en el último mes → media, con el motivo
    f = S.fiabilidad(h, 30, revert={"ratio": 0.9, "ratio_mes": 2.4})
    assert f["nivel"] == "media" and any("último mes" in m and "inflado" in m for m in f["motivos"])
    assert S.fiabilidad(h, 30, revert={"ratio": 0.9, "ratio_mes": 1.3})["nivel"] == "alta"


def test_load_hours_quita_las_horas_con_el_pool_vacio(monkeypatch):
    df = _walk(n=300)
    df["tvl_usd"] = 1e6
    df.loc[50:52, "liquidity"] = 0.0                                         # 3 h vacío: se quitan, sin cortar
    df.loc[51, "tick"] = -887272
    df.loc[150:159, "tvl_usd"] = 10.0                                        # 10 h vacío: hueco, tramo más reciente

    class Con:
        def execute(self, *a):
            return self

        def df(self):
            return df.copy()

        def close(self):
            pass

    monkeypatch.setattr(B, "_connect", lambda: Con())
    monkeypatch.setattr(B, "find_pool", lambda con, key, chain: dict(POOL))
    pool, out = B.load_hours("x", "base")
    assert pool["horas_pool_vacio"] == 13 and out["hour"].iloc[0] == df["hour"].iloc[160]
    assert "huecos" in pool["aviso"] and (out["liquidity"] > 0).all()
