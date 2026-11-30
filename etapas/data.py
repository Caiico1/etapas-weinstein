"""Descarga de velas OHLCV con ccxt (Binance → Kraken) y separación de velas cerradas."""
from dataclasses import dataclass, field

import ccxt
import pandas as pd

from .config import SOURCES, TimeframeConfig

COLUMNS = ["open", "high", "low", "close", "volume"]
_APPROX_MS = {"6h": 21_600_000, "1d": 86_400_000, "1w": 7 * 86_400_000, "1M": 31 * 86_400_000}
_RESAMPLE_RULE = {"1w": "W-MON", "1M": "MS"}


class DataError(Exception):
    """No se han podido obtener datos reales para un símbolo/timeframe."""


@dataclass
class Candles:
    df: pd.DataFrame                  # solo velas cerradas, índice UTC = apertura
    current: pd.Series | None         # vela en curso (no cerrada), si existe
    source: str                       # p. ej. "binance BTC/USDT"
    notes: list[str] = field(default_factory=list)


def candle_close_time(open_time: pd.Timestamp, timeframe: str) -> pd.Timestamp:
    if timeframe == "1M":
        return open_time + pd.DateOffset(months=1)
    return open_time + pd.Timedelta(milliseconds=_APPROX_MS[timeframe])


def split_closed(df: pd.DataFrame, timeframe: str, now: pd.Timestamp):
    """Devuelve (velas cerradas, vela en curso o None)."""
    if df.empty:
        return df, None
    last = df.index[-1]
    if candle_close_time(last, timeframe) > now:
        return df.iloc[:-1], df.iloc[-1]
    return df, None


_exchanges: dict[str, ccxt.Exchange] = {}


def _make_exchange(name: str) -> ccxt.Exchange:
    params = {"enableRateLimit": True, "timeout": 20_000}
    if name == "binance_data":
        # API pública de solo datos de mercado de Binance: mismas velas, sin el bloqueo
        # geográfico de api.binance.com (p. ej. servidores en EE. UU. como los de GitHub).
        ex = ccxt.binance({**params, "options": {"fetchMarkets": ["spot"]}})
        for key, url in ex.urls["api"].items():
            if isinstance(url, str) and url.startswith("https://api.binance.com/api/v3"):
                ex.urls["api"][key] = url.replace("https://api.binance.com", "https://data-api.binance.vision")
        return ex
    return getattr(ccxt, name)(params)


def _get_exchange(name: str) -> ccxt.Exchange:
    if name not in _exchanges:
        ex = _make_exchange(name)
        ex.load_markets()
        _exchanges[name] = ex
    return _exchanges[name]


# Días desde el cierre de la última vela a partir de los que se da el par por parado (retirado o sin cotizar)
MAX_STALE_DAYS = 4


def listed(ex, pair: str) -> bool:
    """El exchange cotiza el par hoy. Uno retirado (UNI/ETH en Binance, may-2026) sigue en la lista de
    mercados y devuelve sus velas viejas, pero con `active` a False."""
    if pair not in ex.markets:
        return False
    m = ex.markets[pair] if isinstance(ex.markets, dict) else None
    return not (isinstance(m, dict) and m.get("active") is False)


def _check_fresh(df: pd.DataFrame, timeframe: str, now: pd.Timestamp, pair: str) -> None:
    """DataError si la última vela cerró hace más de MAX_STALE_DAYS (el precio no es de hoy)."""
    last = df.index[-1]
    if now - candle_close_time(last, timeframe) > pd.Timedelta(days=MAX_STALE_DAYS):
        raise DataError(f"{pair} no tiene velas recientes (la última es del {last:%d-%m-%Y})")


def _fetch_rows(ex: ccxt.Exchange, symbol: str, timeframe: str, bars: int) -> list:
    now_ms = ex.milliseconds()
    since = now_ms - bars * _APPROX_MS[timeframe]
    rows: list = []
    for _ in range(100):  # tope de páginas por seguridad
        batch = ex.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
        new = [r for r in batch if not rows or r[0] > rows[-1][0]]
        if not new:
            break
        rows.extend(new)
        since = rows[-1][0] + 1
        if rows[-1][0] + _APPROX_MS["1d"] > now_ms:  # ya llegamos a la vela actual
            break
    return rows


def _to_frame(rows: list) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["ts", *COLUMNS])
    df.index = pd.to_datetime(df.pop("ts"), unit="ms", utc=True)
    df.index.name = "time"
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df.astype(float)


def _resample(daily: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    rule = _RESAMPLE_RULE[timeframe]
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    out = daily.resample(rule, label="left", closed="left").agg(agg).dropna()
    # La primera vela suele estar incompleta (el diario no empieza en su inicio): se descarta
    if len(out) and daily.index[0] > out.index[0]:
        out = out.iloc[1:]
    return out


def _download(name: str, ex: ccxt.Exchange, pair: str, cfg: TimeframeConfig) -> tuple[pd.DataFrame, list[str]]:
    """Velas de `pair` en el marco de `cfg` (si el exchange no tiene ese marco, se agregan del diario)."""
    notes = []
    if cfg.key in ex.timeframes:
        rows = _fetch_rows(ex, pair, cfg.key, cfg.history + 2)
        df = _to_frame(rows) if rows else pd.DataFrame(columns=COLUMNS)
    else:
        days = cfg.history * (31 if cfg.key == "1M" else 7)
        rows = _fetch_rows(ex, pair, "1d", days)
        df = _resample(_to_frame(rows), cfg.key) if rows else pd.DataFrame(columns=COLUMNS)
        notes.append(f"{name} no ofrece velas {cfg.key}: construidas a partir del diario "
                     f"({len(rows)} velas diarias disponibles)")
    if df.empty:
        raise DataError("la fuente no devolvió velas")
    return df, notes


def fetch_candles(symbol: str, cfg: TimeframeConfig, now: pd.Timestamp | None = None) -> Candles:
    """Descarga velas reales. Lanza DataError si todas las fuentes fallan."""
    now = now or pd.Timestamp.now(tz="UTC")
    errors = []
    for name, pattern in SOURCES:
        pair = pattern.format(sym=symbol.upper())
        try:
            ex = _get_exchange(name)
            if not listed(ex, pair):
                raise DataError(f"el par {pair} no existe o ya no cotiza")
            df, notes = _download(name, ex, pair, cfg)
            _check_fresh(df, cfg.key, now, pair)
            closed, current = split_closed(df, cfg.key, now)
            if name != SOURCES[0][0]:
                notes.append(f"Datos de {name} {pair} (fallo en {SOURCES[0][0]})")
            return Candles(closed, current, f"{name} {pair}", notes)
        except (ccxt.BaseError, DataError, OSError) as e:
            errors.append(f"{name} {pair}: {type(e).__name__}: {str(e)[:160]}")
    raise DataError("No se pudieron descargar datos. " + " | ".join(errors))


STABLES = {"USDC", "USDT", "USD", "DAI"}


def invert_candles(df: pd.DataFrame) -> pd.DataFrame:
    """Velas de quote/base a partir de base/quote: el máximo pasa a ser 1/mínimo y viceversa."""
    return pd.DataFrame({"open": 1 / df["open"], "high": 1 / df["low"], "low": 1 / df["high"],
                         "close": 1 / df["close"], "volume": df["volume"]}, index=df.index)


def canonical_pair(base: str, quote: str) -> tuple[str, str]:
    """Orientación en la que cotiza el par en la primera fuente disponible (ETH/BTC, no BTC/ETH).
    El método del rango mide los movimientos en precio, no en proporción, así que analizar siempre
    en la misma orientación garantiza que ETH/BTC y BTC/ETH den el mismo rango para el mismo pool.
    Con una moneda estable, el activo va siempre primero."""
    base, quote = base.upper(), quote.upper()
    if quote in STABLES:
        return base, quote
    for name, _ in SOURCES:
        try:
            ex = _get_exchange(name)
        except (ccxt.BaseError, OSError):
            continue
        if listed(ex, f"{base}/{quote}"):
            return base, quote
        if listed(ex, f"{quote}/{base}"):
            return quote, base
    return base, quote


def fetch_pair_candles(base: str, quote: str, cfg: TimeframeConfig,
                       now: pd.Timestamp | None = None) -> Candles:
    """Velas del precio de `base` en `quote`. Con una moneda estable, las del activo en dólares
    (fetch_candles). Con dos activos volátiles, el par directo del exchange (ETH/BTC) o el inverso
    invertido (BTC/ETH a partir de ETH/BTC). Lanza DataError si ninguna fuente lo tiene."""
    base, quote = base.upper(), quote.upper()
    if quote in STABLES:
        return fetch_candles(base, cfg, now)
    now = now or pd.Timestamp.now(tz="UTC")
    errors = []
    for name, _ in SOURCES:
        try:
            ex = _get_exchange(name)
            options = [(f"{base}/{quote}", False), (f"{quote}/{base}", True)]
            pair, inverted = next(((p, inv) for p, inv in options if listed(ex, p)), (None, None))
            if pair is None:
                raise DataError(f"no cotiza {base}/{quote} ni {quote}/{base}")
            df, notes = _download(name, ex, pair, cfg)
            _check_fresh(df, cfg.key, now, pair)
            if inverted:
                df = invert_candles(df)
                notes.append(f"Precio de {base}/{quote} calculado invirtiendo {pair}")
            closed, current = split_closed(df, cfg.key, now)
            return Candles(closed, current, f"{name} {pair}" + (" (invertido)" if inverted else ""), notes)
        except (ccxt.BaseError, DataError, OSError) as e:
            errors.append(f"{name}: {type(e).__name__}: {str(e)[:160]}")
    raise DataError(f"No se pudieron descargar datos de {base}/{quote}. " + " | ".join(errors))


# ---------------------------------------------------------------- acciones (Yahoo Finance)

_YF_INTERVAL = {"1d": "1d", "1w": "1wk", "1M": "1mo"}


def fetch_stock_candles(ticker: str, cfg: TimeframeConfig, now: pd.Timestamp | None = None) -> Candles:
    """Velas de una acción o ETF desde Yahoo Finance (ticker de Yahoo: NVDA, SPY, SAN.MC...).

    Los precios se ajustan por dividendos y splits: es la rentabilidad total, la misma que
    replican los tokens de Ondo (NVDAon...). Lanza DataError si no hay datos.
    """
    import yfinance as yf

    now = now or pd.Timestamp.now(tz="UTC")
    try:
        raw = yf.Ticker(ticker).history(period="max", interval=_YF_INTERVAL[cfg.key], auto_adjust=True)
    except Exception as e:  # yfinance lanza excepciones de varios tipos
        raise DataError(f"Yahoo Finance {ticker}: {type(e).__name__}: {str(e)[:160]}") from e
    if raw is None or raw.empty or not isinstance(raw.index, pd.DatetimeIndex):
        raise DataError(f"Yahoo Finance no tiene datos de {ticker}. Revisa el ticker "
                        f"(ejemplos: NVDA, SPY, SAN.MC para bolsa española)")
    df = raw.rename(columns=str.lower)[COLUMNS].astype(float).dropna(subset=["open", "high", "low", "close"])
    # Fecha local del mercado (una sesión de Madrid del día 24 es la vela del 24, no del 23 en UTC)
    df.index = pd.DatetimeIndex(df.index.tz_localize(None).normalize()).tz_localize("UTC")
    df.index.name = "time"
    df = df[~df.index.duplicated(keep="last")].tail(cfg.history + 1)
    closed, current = split_closed(df, cfg.key, now)
    return Candles(closed, current, f"Yahoo Finance {ticker} (ajustado por dividendos y splits)")


# ---------------------------------------------------------------- tokens de Ondo (NVDAon...)

ONDO_VENUES = [("mexc", "{t}ON/USDT"), ("bingx", "{t}ON/USDT")]


def fetch_ondo_token(ticker: str) -> dict | None:
    """Precio actual del token de Ondo de una acción de EE. UU. (p. ej. NVDA → NVDAon), si cotiza
    en algún exchange de ONDO_VENUES. Devuelve None si no existe o no se puede consultar."""
    if not ticker.isalnum():          # Ondo solo tokeniza acciones de EE. UU. (sin sufijo de mercado)
        return None
    for name, pattern in ONDO_VENUES:
        pair = pattern.format(t=ticker.upper())
        try:
            ex = _get_exchange(name)
            if pair not in ex.markets:
                continue
            price = ex.fetch_ticker(pair).get("last")
            if price:
                return {"token": f"{ticker.upper()}on", "exchange": name, "par": pair, "precio": float(price)}
        except (ccxt.BaseError, OSError):
            continue
    return None
