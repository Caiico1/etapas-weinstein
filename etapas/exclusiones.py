"""Tokens que no se pueden usar y que por tanto no se proponen en ningún sitio.

USDT: excluido el 30-nov-2026 porque el usuario no puede utilizarlo en España. También sus versiones puenteadas
(USDT0 / USD₮0, USDT.e) y syrupUSDT, cuyo valor depende de él. XAUt (oro de Tether) es otro token y no se
excluye. Para volver a usar uno, bórralo de EXCLUIDOS (y de metapro-db, metapro/ingest.py).

Lo usan /pool y el cribado (descubrir, cribado, tema, pools, oportunidad, vigilancia, aave) y el simulador
(pools_recientes, ranking, calibración, pantalla, perpetuo). NO se aplica a leer o vigilar una posición ya
abierta (hay que poder salir de ella) ni a los precios de Binance (BTC/USDT es solo la cotización).
"""
from __future__ import annotations

EXCLUIDOS = {"USDT", "USDT0", "USD₮0", "USD₮", "USDT.E", "SYRUPUSDT"}
MOTIVO = "USDT está excluido: no se puede utilizar en España (etapas/exclusiones.py)"


def excluido(symbol: str | None) -> bool:
    return (symbol or "").strip().upper() in EXCLUIDOS


def par_excluido(texto: str | None) -> bool:
    """«ETH/USDT», «WETH-USDT 0.05%», «XAUt/USD₮0»… contienen un token excluido."""
    par = (texto or "").replace("-", "/").replace(" ", "/")
    return any(excluido(x) for x in par.split("/"))


def pool_permitido(p: dict) -> bool:
    """Para los pools de MetaProDB, con `symbol0` y `symbol1`."""
    return not (excluido(p.get("symbol0")) or excluido(p.get("symbol1")))
