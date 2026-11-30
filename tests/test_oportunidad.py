"""Oportunidades por par: parseo, comprobación histórica del método, elección y análisis completo
con datos falsos (sin red)."""
import math

import numpy as np
import pandas as pd
import pytest

from etapas import oportunidad as op
from etapas import pools as P
from etapas.analysis import AssetResult, analyze_candles
from etapas.config import TIMEFRAMES
from etapas.data import Candles, invert_candles
from etapas.descubrir import TOKENS, tokens_for
from etapas.liquidez import divergence
from etapas.pools import Pool, PoolState
from synth import cycle_for, ohlcv_from_close


# ---------------------------------------------------------------- par y tokens

@pytest.mark.parametrize("text, pair", [("eth/usdc", ("ETH", "USDC")), ("WETH-USDC", ("ETH", "USDC")),
                                        ("cbBTC/WETH", ("BTC", "ETH")), ("ETH BTC", ("ETH", "BTC")),
                                        ("USDC/ETH", ("ETH", "USDC")), ("SOL/USD", ("SOL", "USD"))])
def test_parse_pair(text, pair):
    assert op.parse_pair(text)[:2] == pair


@pytest.mark.parametrize("text", ["USDC/USDT", "ETH/ETH", "ETH", "ADA/USDC"])
def test_parse_pair_rejects(text):
    with pytest.raises(ValueError):
        op.parse_pair(text)


def test_token_registry():
    for chain, reg in TOKENS.items():
        addrs = [a for toks in reg.values() for _, a, _ in toks]
        assert len(addrs) == len(set(addrs)), chain
        assert all(0 < d <= 18 for toks in reg.values() for _, _, d in toks)
    assert [s for s, _, _ in tokens_for("arbitrum", "USD")] == ["USDC"]      # USDT excluido
    assert tokens_for("base", "SOL") == []


def test_invert_candles():
    df = pd.DataFrame({"open": [2.0], "high": [4.0], "low": [1.0], "close": [2.5], "volume": [7.0]})
    inv = invert_candles(df)
    assert inv.iloc[0].tolist() == [0.5, 1.0, 0.25, 0.4, 7.0]
    assert (inv["high"] >= inv[["open", "close"]].max(axis=1)).all()
    assert (inv["low"] <= inv[["open", "close"]].min(axis=1)).all()


# ---------------------------------------------------------------- comprobación histórica

def _walk(n=700, seed=0, vol=0.02):
    rng = np.random.default_rng(seed)
    return ohlcv_from_close(100 * np.exp(np.cumsum(rng.normal(0, vol, n))), rng, wick=vol / 2)


def test_backtest_matches_method_and_scales_with_width():
    cfg = TIMEFRAMES["1d"]
    r = analyze_candles(Candles(_walk(), None, "test"), cfg)
    bt = op.backtest(r, 300)
    assert bt.samples == 300
    assert 0.7 < bt.inside < 0.9                         # ~80 %, como el método validado
    assert bt.mean_result < 0 and bt.per_width < 0       # frente a mantener, siempre se pierde algo
    e1, e2 = bt.expected(95, 105), bt.expected(90, 110)
    assert e2 / e1 == pytest.approx(math.log(110 / 90) / math.log(105 / 95))
    short = op.backtest(analyze_candles(Candles(_walk(50), None, "test"), cfg), 300)
    assert short.inside is None                          # con pocos ciclos no se inventa nada


def test_backtest_result_is_divergence_formula():
    """El resultado de cada ciclo es la fórmula de Uniswap v3 al precio de cierre del ciclo."""
    cfg = TIMEFRAMES["1d"]
    r = analyze_candles(Candles(_walk(400, 3), None, "test"), cfg)
    bt = op.backtest(r, 30)
    df = r.candles
    from etapas.config import LP_QUANTILE
    from etapas.indicators import expected_range
    vals = []
    for t in range(len(df) - 31, len(df) - 1):
        lo, hi = expected_range(df.iloc[:t + 1], r.history["atr"].iloc[:t + 1], LP_QUANTILE, cfg.range_lookback)
        vals.append(divergence(df["close"].iloc[t], df["close"].iloc[t + 1], lo, hi))
    assert bt.mean_result == pytest.approx(np.mean(vals))


# ---------------------------------------------------------------- análisis completo sin red

POOL_ARB = Pool("arbitrum-uniswap-x", "ETH/USDC", "Uniswap v3", "arbitrum",
                "0xc6962004f452be9203591991d15f6b388e09e8d0", "WETH/USDC", 0.0005, 10, 18, 6, True)
POOL_ETH = Pool("ethereum-uniswap-y", "ETH/USDC", "Uniswap v3", "ethereum",
                "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640", "USDC/WETH", 0.0005, 10, 6, 18, False)
POOL_THIN = Pool("base-uniswap-z", "ETH/USDC", "Uniswap v3", "base", "0x0000000000000000000000000000000000000001",
                 "WETH/USDC", 0.01, 200, 18, 6, True)


def _fake_asset(symbol, fetch=None, provisional=True):
    res = {}
    for k, cfg in TIMEFRAMES.items():
        df, _ = cycle_for(cfg, seed=1)
        res[k] = analyze_candles(Candles(df, None, "sintético"), cfg, provisional=False)
    return AssetResult(symbol, res)


@pytest.fixture
def fake_world(monkeypatch):
    price = _fake_asset("ETH").last_price
    monkeypatch.setattr(op, "analyze_symbol", _fake_asset)
    monkeypatch.setattr(op, "_quote_usd", lambda q: 1.0)
    monkeypatch.setattr(op, "discover", lambda b, q: ([POOL_ARB, POOL_ETH, POOL_THIN], []))
    states = {POOL_ARB.id: PoolState(price, 10 ** 19, 0.25, 5e7, 5e7),
              POOL_ETH.id: PoolState(price, 10 ** 19, 0.25, 5e7, 9e7),
              POOL_THIN.id: PoolState(price, 10 ** 15, 0.25, 1e4, 2e5)}
    monkeypatch.setattr(P, "fetch_states", lambda pools: states)
    monkeypatch.setattr(P, "median_volume", lambda pool: 4e7)
    monkeypatch.setattr(op, "gas_costs", lambda chains: ({"arbitrum": 0.1, "ethereum": 1.5}, []))
    return price


def test_analyze_end_to_end(fake_world):
    rep = op.analyze("ETH/USDC", 5000)
    assert not rep.error and rep.price == fake_world
    assert any("TVL 200 k$" in x for x in rep.illiquid)                # el pool pequeño no entra
    daily_eth = [o for o in rep.opportunities if o.cycle == "1d" and o.pool.chain == "ethereum"]
    assert daily_eth and all("Ethereum" in o.excluded for o in daily_eth)
    for o in rep.opportunities:
        if o.base_amount is not None:                                   # el depósito suma el capital
            total = o.base_amount * o.quote.pool_price + o.quote_amount
            assert total == pytest.approx(5000)
            assert o.quote.low <= rep.ranges[o.cycle][0] and o.quote.high >= rep.ranges[o.cycle][1]
        if not o.excluded:
            assert o.level in ("apta", "precaución") and o.net_cycle > 0 and o.net_safe > 0
            assert o.net_cycle == pytest.approx(o.fees_cycle + o.expected_result * 5000 - o.gas_usd - o.swap_cycle)
    ok = sorted((o for o in rep.opportunities if not o.excluded), key=op._recovery_key)
    assert rep.proposals == op.choose(rep.opportunities)
    if ok:
        assert rep.proposals[0] is ok[0]
    text = op.render(rep)
    assert "Etapas del par" in text and "Todas las combinaciones evaluadas" in text
    # La tabla de combinaciones enseña el IL y la cuenta completa: comisiones + IL − gas = neto
    rows = [[c.strip() for c in line.strip("|").split("|")]
            for line in text.split("## Todas las combinaciones evaluadas")[1].splitlines() if line.startswith("|")]
    assert rows[0][4:9] == ["Comisiones/ciclo", "IL/ciclo", "Gas/reajuste", "Swap/ciclo", "Neto/ciclo"]
    usd = lambda cell: float(cell.replace("$", "").replace(",", ""))
    full = [r for r in rows[2:] if "—" not in r[4:9]]
    assert full
    for r in full:
        assert usd(r[4]) + usd(r[5]) - usd(r[6]) - usd(r[7]) == pytest.approx(usd(r[8]), abs=0.03)
    data = op.to_json(rep)
    assert data["par"] == "ETH/USDC" and len(data["combinaciones"]) == len(rep.opportunities)


def test_choose_prefers_another_cycle():
    def o(cycle, pool, apr):
        x = op.Opportunity(cycle, cycle, 1, "apta", [], pool, None, op.Backtest(0.8, -0.01, 50))
        x.net_apr = apr
        return x
    a, b, c = o("1w", POOL_ARB, 0.3), o("1w", POOL_ETH, 0.2), o("1M", POOL_ARB, 0.1)
    assert op.choose([b, c, a]) == [a, c]
    assert op.choose([a, b]) == [a, b]
    assert op.choose([]) == []


def test_choose_prefers_shortest_recovery():
    def o(cycle, pool, apr, days):
        x = op.Opportunity(cycle, cycle, 1, "apta", [], pool, None, op.Backtest(0.8, -0.01, 50))
        x.net_apr, x.recovery_days = apr, days
        return x
    slow, fast, nostop = o("1w", POOL_ARB, 0.4, 120), o("1M", POOL_ARB, 0.1, 30), o("1d", POOL_ETH, 0.9, None)
    assert op.choose([slow, nostop, fast]) == [fast, slow]          # la de menos días primero; sin stop, al final


def test_max_loss_and_recovery():
    x = op.Opportunity("1w", "Semanal", 7, "apta", [], POOL_ARB, None, op.Backtest(0.8, -0.01, 50), gas_usd=1.0)
    x.scenarios = {"stop": (1800.0, -0.10)}
    x.entry_cost, x.fees_cycle = 2.0, 70.0                           # 10 $/día de comisiones esperadas
    loss, days = op.max_loss(x, 5000, 0.001)
    assert loss == pytest.approx(500 + 2 + 1 + 4500 * 0.001)        # stop + entrada + gas + volver a USDC
    assert days == pytest.approx(loss / 10)
    x.scenarios["stop_alto"] = (2600.0, -0.15)                      # entre dos volátiles manda el peor stop
    assert op.max_loss(x, 5000, 0.0)[0] == pytest.approx(750 + 3)
    x.scenarios = {}
    assert op.max_loss(x, 5000, 0.0) == (None, None)


def test_invalid_pair_is_reported():
    rep = op.analyze("USDC/USDT")
    assert rep.error and "No se puede analizar" in op.render(rep)


# ---------------------------------------------------------------- decisión en dos pasos

def test_decision_two_steps():
    """Paso 1 (etapa) y paso 2 (rentabilidad): abrir, abrir con precaución, vigilar y cuánto falta."""
    o = op.Opportunity("1w", "Semanal", 7.0, "apta", [], None, None, op.Backtest(0.8, -0.01, 50))
    assert op.decision(o, 5000)[0] == op.ABRIR
    o.level = "precaución"
    assert op.decision(o, 5000)[0] == op.PRECAUCION
    # Comisiones 10 $, pérdida con margen + gas + swap 15 $ → neto con margen −5 $; Aave 1 % anual
    o.excluded, o.fees_cycle, o.net_safe, o.aave_apy = "resultado neto estimado negativo", 10.0, -5.0, 0.01
    state, why = op.decision(o, 5000)
    bar = 0.01 * 5000 * 7 / 365
    assert state == op.VIGILAR and op.fee_gap(o, 5000) == pytest.approx((15 + bar) / 10)
    assert "veces las de hoy" in why
    o.net_safe = None
    assert op.decision(o, 5000)[0] == op.SIN_DATOS


def test_pool_size_decides_the_cycles(fake_world, monkeypatch):
    """Pool grande → sin ciclo diario; pequeño → todos. El veto no pide más comisiones."""
    assert [op.tvl_group(x) for x in (None, 2e6, 1.5e7, 5e7)] == [None, "pequeño", "pequeño", "grande"]
    assert op.group_veto("1d", 5e7) and not op.group_veto("1M", 5e7)
    assert not any(op.group_veto(k, 2e6) for k in ("1d", "1w", "1M")) and not op.group_veto("1d", None)
    rep = op.analyze("ETH/USDC", 5000)                       # en fake_world los dos pools son grandes
    daily = [o for o in rep.opportunities if o.cycle == "1d" and o.pool.chain == "arbitrum" and o.net_cycle]
    assert daily and all(o.out_of_term and "largo plazo" in o.excluded for o in daily)
    assert all(o.cycle != "1d" for o in rep.proposals)
    o = daily[0]
    assert op.decision(o, 5000) == (op.SIN_DATOS, o.excluded)          # sin «necesitaría X veces»
    rows, _ = op.checklist(rep, o)
    assert any(c == "El ciclo encaja con el tamaño del pool" and st == op.FAIL for _, st, c, _ in rows)
    states = P.fetch_states([])
    for k in list(states):                                               # ahora, pools pequeños
        st = states[k]
        states[k] = PoolState(st.price, st.liquidity, st.protocol_cut, st.volume_24h, 5e6 if st.tvl > 1e6 else st.tvl)
    small = op.analyze("ETH/USDC", 5000)
    assert not any(o.out_of_term for o in small.opportunities)


def test_backtest_conditioned_on_stage():
    """En precaución la pérdida se estima solo con los ciclos abiertos en esa etapa."""
    cfg = TIMEFRAMES["1w"]
    df, _ = cycle_for(cfg, seed=3)
    r = analyze_candles(Candles(df, None, "sintético"), cfg)
    stages = r.history["stage"].to_numpy()[:-1]
    for s in (1, 2, 3, 4):
        bt = op.backtest(r, 500, stage=s)
        assert bt.stage == s and bt.samples <= int((stages == s).sum())
    full = op.backtest(r, 500)
    assert full.stage is None and full.samples >= max(op.backtest(r, 500, stage=s).samples for s in (1, 2, 3, 4))


def test_inverted_pair_is_analyzed_in_canonical_orientation(fake_world, monkeypatch):
    monkeypatch.setattr(op, "canonical_pair", lambda b, q: ("ETH", "BTC"))
    monkeypatch.setattr(op, "_quote_usd", lambda q: 84000.0)
    seen = []
    monkeypatch.setattr(op, "discover", lambda b, q: (seen.append((b, q)) or [], []))
    rep = op.analyze("BTC/ETH", 5000)
    assert (rep.base, rep.quote) == ("ETH", "BTC") and seen == [("ETH", "BTC")]
    assert any(w.startswith("Se analiza como ETH/BTC") for w in rep.warnings)
    assert "> Se analiza como ETH/BTC" in op.render(rep)


def test_analyze_can_be_limited_to_some_networks(fake_world):
    rep = op.analyze("ETH/USDC", 5000, ["arbitrum"])
    assert {o.pool.chain for o in rep.opportunities} == {"arbitrum"}
    assert any("Solo se evalúan pools en: Arbitrum" in w for w in rep.warnings)
    assert all(o.pool.chain == "arbitrum" for o in rep.proposals)


def test_price_proxy_for_assets_without_history(fake_world, monkeypatch):
    """XAUT se analiza con el histórico de PAXG (mismo subyacente), y se avisa."""
    asked = []
    monkeypatch.setattr(op, "fetch_pair_candles", lambda b, q, cfg: asked.append(b))
    monkeypatch.setattr(op, "analyze_symbol", lambda sym, fetch=None: (fetch(sym, None), _fake_asset(sym))[1])
    rep = op.analyze("XAUT/USDC", 5000)
    assert asked == ["PAXG"] and rep.base == "XAUT"
    assert any("histórico de PAXG" in w for w in rep.warnings)


def test_checklist_agrees_with_the_proposal_rules(fake_world):
    rep = op.analyze("ETH/USDC", 5000)
    assert rep.opportunities
    for o in rep.opportunities:
        rows, reading = op.checklist(rep, o)
        failed = any(st == op.FAIL for _, st, _, _ in rows)
        assert failed == bool(o.excluded)                 # un veto en el checklist ⇔ no se propone
        assert reading.startswith("**No cumple**" if o.excluded else "**Cumple**")
        if o.fees_cycle is not None:                      # las filas de rentabilidad repiten la cuenta
            data = {c: st for _, st, c, _ in rows}
            assert (data["El neto es positivo después del gas"] == op.OK) == (o.net_cycle > 0)
            assert (data["Las comisiones del ciclo superan el IL"] == op.OK) == (
                o.fees_cycle + o.expected_result * 5000 > 0)
    text = op.render(rep)
    assert ("Checklist de la propuesta 1" in text) == bool(rep.proposals)
    assert ("qué falla en la mejor combinación de cada ciclo" in text) == (not rep.proposals)
    assert all("checklist" in x and "lectura" in x for x in op.to_json(rep)["combinaciones"])


def test_checklist_shown_for_best_of_each_cycle_when_nothing_is_proposed(fake_world):
    rep = op.analyze("ETH/USDC", 5000)
    rep.proposals = []
    for o in rep.opportunities:
        o.excluded = o.excluded or "resultado neto estimado negativo"
    best = op.best_per_cycle(rep.opportunities)
    assert [o.cycle for o in best] == ["1d", "1w", "1M"]
    text = op.render(rep)
    assert text.count("Lectura: **No cumple**") == 3
    assert "mantén el capital en USDC" in text                     # regla del capital parado
    assert op.to_json(rep)["capital_parado"].startswith("Mientras tanto")


# ---------------------------------------------------------------- stop-loss, costes y avisos

def test_backtest_measures_the_stop_loss():
    cfg = TIMEFRAMES["1d"]
    r = analyze_candles(Candles(_walk(), None, "test"), cfg)
    bt = op.backtest(r, 300)
    assert 0 <= bt.stop_hit < 0.06                       # cuantil 99 %: salta muy pocas veces
    assert bt.stop_hit < 1 - bt.inside                   # mucho menos que las salidas del rango
    assert bt.mean_with_stop is not None
    cross = op.backtest(r, 300, cross=True)              # entre volátiles, stop también por arriba
    assert cross.stop_hit >= bt.stop_hit


def test_stop_levels_never_inside_the_range():
    assert op.stop_levels(95, 105, 97, 103, cross=True) == (95, 105)
    assert op.stop_levels(95, 105, 90, 110, cross=False) == (90, None)
    # Nunca más de un 10 % más allá del borde (el cuantil 99 % mensual puede quedar muy lejos)
    lo, hi = op.stop_levels(100, 200, 50, 400, cross=True)
    assert lo == pytest.approx(90) and hi == pytest.approx(220)


def test_scenarios_costs_and_new_checklist_rows(fake_world):
    rep = op.analyze("ETH/USDC", 5000)
    priced = [o for o in rep.opportunities if o.net_cycle is not None]
    assert priced
    for o in priced:
        p_min, r_min = o.scenarios["min"]
        p_stop, r_stop = o.scenarios["stop"]
        assert p_stop <= p_min and r_stop <= r_min < 0 < o.scenarios["max"][1]    # frente a USDC
        assert "stop_alto" not in o.scenarios                                    # con estable, no hay
        assert o.entry_swapped == pytest.approx(5000 * o.quote.asset_share, rel=1e-6)
        assert o.entry_cost > 0 and o.swap_cycle >= 0
        rows, _ = op.checklist(rep, o)
        conds = {c: st for _, st, c, _ in rows}
        assert "Stop-loss definido de antemano" in conds
        assert conds["El volumen diario supera el TVL del pool"] in (op.OK, op.WARN)
        assert conds["Los tokens no dependen de un custodio ni de un puente"] == op.OK      # WETH y USDC
        assert conds["La estable tiene respaldo 1:1 en efectivo y letras del Tesoro"] == op.OK
        # Los criterios nuevos son avisos: nunca vetan
        assert all(st != op.FAIL for b, st, _, _ in rows if b in ("Eficiencia", "Riesgo"))
    text = op.render(rep)
    if rep.proposals:
        assert "**Stop-loss**" in text and "**Fondeo**" in text and "Escenarios sin comisiones" in text


def test_usdt_and_custodied_tokens_are_flagged(fake_world, monkeypatch):
    from etapas import exclusiones                                         # si algún día se vuelve a permitir USDT
    monkeypatch.setattr(exclusiones, "EXCLUIDOS", set())
    pool = Pool("arbitrum-uniswap-w", "BTC/USDT", "Uniswap v3", "arbitrum",
                "0x0000000000000000000000000000000000000002", "WBTC/USDT", 0.0005, 10, 8, 6, True)
    monkeypatch.setattr(op, "discover", lambda b, q: ([pool], []))
    price = fake_world
    monkeypatch.setattr(P, "fetch_states", lambda pools: {pool.id: PoolState(price, 10 ** 19, 0.25, 5e7, 5e7)})
    rep = op.analyze("BTC/USDT", 5000)
    o = next(o for o in rep.opportunities if o.net_cycle is not None)
    conds = {c: (st, d) for _, st, c, d in op.checklist(rep, o)[0]}
    assert conds["La estable tiene respaldo 1:1 en efectivo y letras del Tesoro"][0] == op.WARN
    assert "BitGo" in conds["Los tokens no dependen de un custodio ni de un puente"][1]
