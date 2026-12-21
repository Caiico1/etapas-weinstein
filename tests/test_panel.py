"""Pares en la lista de seguimiento, matriz de etapas, barras de rango y veredicto de pool (sin red)."""
from etapas import rutina
from etapas.analysis import AssetResult, analyze_candles, analyze_symbol, parse_symbol
from etapas.config import TIMEFRAMES
from etapas.data import Candles
from etapas.liquidez import analyze_liquidity
from etapas.report_panel import matrix_html, pool_verdict_html, range_bar, range_bars_html
from synth import cycle_for


def _fetch(ticker, cfg):
    df, _ = cycle_for(cfg, seed=1)
    return Candles(df, None, "sintético")


def _pair(symbol="ETH/BTC"):
    return analyze_symbol(f"par:{symbol}", fetch=_fetch)


def test_parse_and_load_pairs(tmp_path):
    assert parse_symbol("par: eth / btc") == ("par", "ETH/BTC")
    f = tmp_path / "watchlist.txt"
    f.write_text("BTC\npar:ETH/BTC\npar:eth/btc\npar:ETHBTC\n", encoding="utf-8")
    symbols, warnings = rutina.load_watchlist(f)
    assert symbols == ["BTC", "par:ETH/BTC"]
    assert any("repetido" in w for w in warnings) and any("ETHBTC" in w for w in warnings)


def test_pair_asset_identity_and_liquidity():
    a = _pair()
    assert (a.kind, a.key, a.file_stem, a.base, a.quote) == ("par", "par:ETH/BTC", "par_ETH-BTC", "ETH", "BTC")
    assert not a.error and a.last_price
    liq = analyze_liquidity(a, fetch=lambda pools: {})
    assert liq.quote == "BTC" and liq.pools == []
    assert "etapas.oportunidad ETH/BTC" in liq.note
    assert all(p.level in ("apta", "precaución") for p in liq.profiles)


def test_report_pool_links_go_to_uniswap():
    from etapas.liquidez import PoolQuote
    from etapas.pools import pools_for
    from etapas.report_liquidez import _quote_cells
    pool = next(p for p in pools_for("ETH")[0] if p.dex.startswith("Uniswap"))
    cell = _quote_cells(PoolQuote(pool, 1.0, 2.0, 1, 2), 1000)
    assert f'href="https://app.uniswap.org/explore/pools/{pool.chain}/{pool.address}"' in cell
    assert "geckoterminal" not in cell


def test_agent_prompt_file_for_pair(tmp_path):
    from etapas.agentes import write_prompt
    assert write_prompt({"activo": "ETH/BTC"}, tmp_path).name == "ETH-BTC.md"


def test_matrix_marks_changes_and_links_pairs():
    a = _pair()
    a.liquidity = analyze_liquidity(a, fetch=lambda pools: {})
    bad = AssetResult("MALO", {}, "sin datos de ningún exchange")
    out = matrix_html([a, bad], [{"simbolo": "par:ETH/BTC", "marco": "Semanal", "texto": "etapa 1 → 2"}])
    assert 'href="etapas_par_ETH-BTC.html"' in out
    assert out.count('class="mnew"') == 1
    assert "sin datos de ningún exchange" in out
    assert 'data-f="e' in out and "nuevo" in out


def test_range_bar_places_price_and_levels():
    from etapas import rangos
    cfg = TIMEFRAMES["1d"]
    df, _ = cycle_for(cfg, seed=1)
    r = analyze_candles(Candles(df, None, "sintético"), cfg)
    rg = rangos.por_marco(df)["1d"]
    sup, res = rg["soporte"], rg["resistencia"]
    html = range_bar(r, res * 1.5, rg)
    assert "por encima de la resistencia" in html and "Soporte" in html and "Resistencia" in html
    assert "Weinstein:" in html and rg["motivo_soporte"] in html
    inside = range_bar(r, (sup + res) / 2, rg)
    assert "al 50 % del rango" in inside.replace("50%", "50 %")
    assert range_bar(r, res, None) == ""


def test_metapro_ranges_match_btc_capture_20_dec():
    """Captura de Metapro del 21-dic-2026 (vela diaria del 20-dic): las nueve cifras al céntimo."""
    import pandas as pd
    from pathlib import Path
    from etapas import rangos
    f = Path(__file__).parent / "datos" / "btc_1d_hasta_2026-12-20.csv"
    d = pd.read_csv(f, index_col=0, parse_dates=True)
    out = rangos.por_marco(d)
    want = {"1d": (42727.53, 45736.33, 48745.12), "1w": (40832.87, 48746.65, 56660.42),
            "1M": (36156.32, 52910.39, 69664.46)}
    for k, (s, m, r) in want.items():
        got = out[k]
        assert (round(got["soporte"], 2), round(got["medio"], 2), round(got["resistencia"], 2)) == (s, m, r), k
    assert out["1d"]["vol"] == 0.1 and rangos.etiqueta_vol(0.1) == "baja"


def test_pool_verdict_card_shows_profiles_and_command():
    a = _pair()
    a.liquidity = analyze_liquidity(a, fetch=lambda pools: {})
    card = pool_verdict_html(a, "https://github.com/x/y/actions/workflows/pool.yml")
    assert "¿Pool ahora? ETH/BTC" in card
    assert all(name in card for name in ("Diaria", "Semanal", "Mensual"))
    assert "python -m etapas.oportunidad ETH/BTC" in card and "desde GitHub" in card
    assert range_bars_html(a).count('class="bar-card"') == 3
    assert pool_verdict_html(AssetResult("NVDA", {}, kind="accion")) == ""


def test_pool_column_separates_stage_from_profitability():
    """Paso 1 (color) y paso 2 (✓ y decisión): el ✓ solo sale si /pool propondría la combinación."""
    from types import SimpleNamespace as NS
    from etapas import oportunidad as op
    from etapas.report_liquidez import liquidity_html
    a = _pair()
    a.liquidity = analyze_liquidity(a, fetch=lambda pools: {})
    quote = NS(low=0.028, high=0.031, tick_lower=1, tick_upper=2, pool_price=0.029, asset_share=0.5,
               tvl=1e7, fee_day=1.0, fee_apr=0.07)

    def opp(cycle, excluded, net_apr, net_safe=-5.0, label="Uniswap v3 · Base · WETH/cbBTC 0,30 %"):
        pool = NS(label=label, app_url=f"https://app.uniswap.org/{label[-6:]}", url="https://x")
        o = op.Opportunity(cycle, cycle, 7.0, "apta", [], pool, quote, op.Backtest(0.8, -0.01, 50))
        o.excluded, o.net_apr, o.fees_cycle, o.net_safe, o.aave_apy = excluded, net_apr, 10.0, net_safe, 0.0
        o.net_cycle, o.net_safe_apr, o.expected_result = net_apr * 100, net_safe / 100, -0.002
        return o

    def report(opps):
        return NS(capital=5000, opportunities=opps, base="ETH", quote="BTC", asset=a, illiquid=[],
                  stages={k: (lv, []) for k, lv in (("1d", "apta"), ("1w", "precaución"), ("1M", "apta"))},
                  ranges={k: (0.028, 0.031) for k in ("1d", "1w", "1M")})

    bad = opp("1w", "resultado neto estimado negativo", -0.092, label="Uniswap v4 · Base · ETH/cbBTC 0,05 %")
    bad.stop_low = 0.0251
    good = opp("1M", "", 0.05, net_safe=3.0)
    good.stop_low, good.stop_high = 0.0262, 0.0334
    a.pool_report = report([bad, good, opp("1M", "", 0.03, net_safe=2.0)])
    out = matrix_html([a], [])
    assert "etapa apta:" in out and "favorable" not in out
    assert "decisión: ABRIR · mensual (+5.0%)" in out and "M✓" in out and "S✓" not in out
    # ¿Pool ahora?: solo los productivos llevan enlace, sea cual sea la etapa; el negativo, sin enlace
    card = pool_verdict_html(a)
    assert card.count("✓ abrir") == 2 and "neto +5.00 $ por ciclo (+5.0% anual" in card
    assert "Ningún pool productivo hoy. El mejor, Uniswap v4 · Base · ETH/cbBTC 0,05 %" in card
    assert "1,5 veces las de hoy" in card and 'href="https://app.uniswap.org/0,05 %"' not in card
    # Stop-loss del método solo en los pools con ✓ (y solo si lo hay)
    assert card.count("stop-loss <b>") == 1 and "(o si sube de <b>" in card
    assert "0.0251" not in card and "0,0251" not in card
    # Par entre dos volátiles: el precio también al revés (ETH por BTC), con los bordes cruzados
    from etapas.report_liquidez import fmt
    assert f"(= {fmt(1 / 0.031)} – {fmt(1 / 0.028)} ETH por BTC)" in card
    assert f"(en ETH por BTC: si sube de {fmt(1 / 0.0262)} o baja de {fmt(1 / 0.0334)})" in card
    # Todos los pools: columna de neto (ganancia o pérdida) también en un par entre volátiles
    sec = liquidity_html(a.liquidity, a.pool_report)
    assert "Neto esperado por ciclo (anual)" in sec and "-9.20 $" in sec and "+5.00 $" in sec
    assert sec.count("Todos los pools (") == 2 and sec.count("sin pools con liquidez suficiente") == 1   # diario
    a.pool_report = report([bad])
    assert "decisión: vigilar · lo más cercano: semanal (-9.2%), faltan comisiones ×1,5" in matrix_html([a], [])
    assert "Ningún pool productivo hoy con 5,000 $" in pool_verdict_html(a)
    a.pool_report = report([])
    assert "decisión: sin pools" in matrix_html([a], [])
    a.pool_report = None
    assert "decisión:" not in matrix_html([a], []) and "no se enlaza ningún pool" in pool_verdict_html(a)


def test_etf_uses_pool_proxy():
    """GLD no tiene pools: el panel usa los del token que sigue su precio (oro tokenizado)."""
    from types import SimpleNamespace as NS
    from etapas.config import POOL_PROXY
    gld = AssetResult("GLD", {}, kind="accion")
    assert POOL_PROXY["GLD"] == "PAXG/USD"
    assert "acción o ETF: sin pools on-chain" in matrix_html.__globals__["_pool_mini"](None, None, "accion")
    gld.pool_report = NS(capital=5000, opportunities=[], base="PAXG", quote="USD", asset=None, illiquid=[],
                         stages={k: ("apta", []) for k in ("1d", "1w", "1M")}, ranges={})
    cell = matrix_html.__globals__["_pool_mini"](None, gld.pool_report, "accion")
    assert "vía PAXG/USD (mismo precio)" in cell and "decisión: sin pools" in cell
    assert "¿Pool ahora? PAXG/USD" in pool_verdict_html(gld) and "sigue el mismo precio" in pool_verdict_html(gld)
    seen = []
    rutina.add_liquidity(gld, [], {"PAXG/USD": "rep"}) or seen
    assert gld.pool_report == "rep"


def test_open_position_hint_uses_the_two_steps():
    """posiciones.txt: dentro o fuera, la decisión de hoy dice si reajustar."""
    from types import SimpleNamespace as NS
    from etapas import oportunidad as op
    o = op.Opportunity("1w", "Semanal", 7.0, "apta", [], NS(label="Uniswap v3 · x"), None, op.Backtest(0.8, -0.01, 50))
    o.excluded, o.net_apr, o.fees_cycle, o.net_safe, o.aave_apy = "resultado neto estimado negativo", -0.05, 10.0, -5.0, 0.0
    rep = NS(capital=5000, opportunities=[o])
    assert "Hoy /pool: vigilar: no reajustes" in rutina.today_hint(rep, outside=True)
    assert "si sale del rango, no reajustes" in rutina.today_hint(rep, outside=False)
    o.excluded = ""
    assert "Hoy /pool: abrir (ciclo semanal, Uniswap v3 · x): reajusta" in rutina.today_hint(rep, outside=True)


def test_power4_level_dates_use_daily_candle():
    """Cada nivel lleva el día de la vela que lo marca, buscado antes en las velas diarias."""
    import pandas as pd
    from etapas.analysis import _level_day
    days = pd.DataFrame({"high": [10.0, 12.5, 11.0], "low": [9.0, 8.25, 9.5]},
                        index=pd.to_datetime(["2026-12-04", "2026-12-05", "2026-12-06"]))
    week = pd.DataFrame({"high": [12.5], "low": [8.25]}, index=pd.to_datetime(["2026-11-30"]))
    assert _level_day(8.25, "low", days, week) == "5-dic-2026"
    assert _level_day(99.0, "high", None, week) == ""
    a = _pair()
    r = a.timeframes["1w"]
    if r.power4_up is not None:
        assert r.power4_dates.get("up")
