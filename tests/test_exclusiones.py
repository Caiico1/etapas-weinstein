"""USDT no se puede utilizar: no se propone en /pool, el cribado ni el simulador (sin red ni BD)."""
import json

import pytest

from etapas import aave, cribado as C, descubrir as D, exclusiones as X, oportunidad as op, perpetuo, pools as P
from etapas import ranking as R, simulador as S, tema as T, vigilancia as V


def test_que_tokens_se_excluyen():
    for s in ("USDT", "usdt", "USD₮0", "USDT0", "USDT.e", "syrupUSDT"):
        assert X.excluido(s), s
    for s in ("USDC", "XAUt", "USDe", "DAI", "EUROC", "USDtb", "", None):
        assert not X.excluido(s), s
    assert X.par_excluido("ETH/USDT") and X.par_excluido("WETH-USDT 0.05%") and X.par_excluido("XAUt/USD₮0 0.3%")
    assert not X.par_excluido("XAUt/PAXG 0.01%") and not X.par_excluido("WETH/USDC 0.05%")


def test_pool_no_busca_usdt_y_usd_es_solo_usdc():
    assert D.tokens_for("ethereum", "USDT") == [] and D.tokens_for("arbitrum", "USDT") == []
    for red in ("ethereum", "base", "arbitrum", "solana"):
        assert [s for s, _, _ in D.tokens_for(red, "USD")] == ["USDC"]
    assert "USDT" not in D.supported_symbols()
    with pytest.raises(ValueError, match="excluido"):
        op.parse_pair("ETH/USDT")
    assert op.parse_pair("ETH/USDC")[:2] == ("ETH", "USDC")
    assert "USDC" in op.analyze("BTC/USDT").error
    assert not any("USDT" in p.pair for a in ("BTC", "ETH", "SOL") for p in P.pools_for(a)[0])
    assert T.chains_with_tokens(T.TEMAS["ether"])


def test_vigilancia_avisa_con_el_motivo(tmp_path):
    f = tmp_path / "oportunidades.txt"
    f.write_text("ETH/USDT 3000\nETH/USDC 3000\n", encoding="utf-8")
    watches, avisos = V.load_watches(f)
    assert [w.pair for w in watches] == ["ETH/USDC"] and len(avisos) == 1 and X.MOTIVO in avisos[0]


def test_cribado_quita_los_pools_con_usdt(monkeypatch):
    tok = {a: D.TOKENS["ethereum"][a][0][1] for a in ("ETH", "USDC", "USDT")}
    item = lambda sym, toks: {"project": next(iter(C.PROJECTS)), "chain": C.NETWORKS["ethereum"], "tvlUsd": 5e7,
                              "symbol": sym, "poolMeta": "0.05%", "volumeUsd7d": 7e8, "underlyingTokens": toks}
    otro = "0x" + "9" * 40
    data = {"data": [item("WETH-USDC", [tok["ETH"], tok["USDC"]]), item("WETH-USDT", [tok["ETH"], tok["USDT"]]),
                     item("PENDLE-USDT", [otro, otro]), item("WETH-RARO", [tok["ETH"], tok["USDT"]])]}
    monkeypatch.setattr(C.P, "_http_json", lambda url: data)
    assert [c.name.split()[0] for c in C.fetch_candidates(["ethereum"], [])] == ["WETH-USDC"]


def test_simulador_ranking_y_perpetuo(tmp_path):
    p = {"chain": "ethereum", "pool_id": "0x1", "tvl": 5e6, "symbol0": "WETH", "symbol1": "USDC"}
    assert R.candidatos([p, p | {"symbol1": "USDT"}, p | {"symbol1": "USD₮0"}]) == [p]
    f = tmp_path / "ranking.json"
    f.write_text(json.dumps({"fecha": "x", "pools": [{"label": "WETH/USDT 0.3%"}, {"label": "WETH/USDC 0.3%"}],
                             "excluidos": [{"label": "ZCHF/USDT 0.01%"}]}), encoding="utf-8")
    r = R.guardado(f)                                                      # un ranking de antes también se filtra
    assert [x["label"] for x in r["pools"]] == ["WETH/USDC 0.3%"] and r["excluidos"] == []
    assert not any("USDT" in s for s in perpetuo.PERPS.values())           # margen en USDC


def test_pools_recientes_y_calibracion_sin_usdt(monkeypatch):
    from etapas import backtest as B, simulador_aviso as A

    class Con:
        def __init__(self, rows): self.rows = rows
        def execute(self, *a): return self
        def fetchall(self): return self.rows
        def close(self): pass
    fila = lambda s1: ("ethereum", "v3", "0x" + s1, f"WETH/{s1}", 500, 10, "WETH", s1, 18, 6, 5e6)
    monkeypatch.setattr(B, "_connect", lambda: Con([fila("USDC"), fila("USDT")]))
    assert [p["symbol1"] for p in S.pools_recientes()] == ["USDC"]
    monkeypatch.setattr(B, "_connect", lambda: Con([("0xa", "base", "WETH", "USDC"), ("0xb", "ethereum", "WETH", "USDT")]))
    assert A.reference_pools() == [("0xa", "base")]


def test_aave_no_lista_usdt(monkeypatch):
    vistos = []
    monkeypatch.setattr(aave, "reserve", lambda chain, token: vistos.append(token))
    aave.markets(["ethereum"])
    assert "USDC" in vistos and "USDT" not in vistos


def test_leer_una_posicion_abierta_sigue_reconociendo_usdt():
    from etapas import seguimiento as G
    assert G._token("ethereum", "0xdAC17F958D2ee523a2206206994597C13D831ec7")[0] == "USDT"
