"""Orquesta descarga + clasificación para un activo y sus tres marcos temporales."""
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

from . import power4
from .classifier import STAGE_NAMES, classify, levels
from .config import ORDER, RANGE_QUANTILE, RANGE_QUANTILE_TYPICAL, TIMEFRAMES, TimeframeConfig
from .data import (Candles, DataError, canonical_pair, fetch_candles, fetch_ondo_token,
                   fetch_pair_candles, fetch_stock_candles)
from .indicators import expected_range


@dataclass
class TimeframeResult:
    timeframe: str
    label: str
    status: str                       # "ok" | "insuficiente" | "error"
    message: str = ""
    notes: list[str] = field(default_factory=list)
    source: str = ""
    ma_len: int | None = None
    candle_time: str = ""
    stage: int | None = None
    stage_name: str = ""
    scores: dict = field(default_factory=dict)
    confidence: float | None = None
    confidence_label: str = ""
    transition: str = ""
    price: float | None = None
    ma: float | None = None
    slope: float | None = None
    slope_threshold: float | None = None
    slope_label: str = ""
    pct_above: float | None = None
    crosses: int | None = None
    structure: str = ""
    prior_change: float | None = None
    prior_since: str = ""
    range_top: float | None = None
    range_bottom: float | None = None
    volume_ratio: float | None = None
    breakout: str = ""
    confirm_level: float | None = None
    invalid_level: float | None = None
    est_low: float | None = None      # rango extremo de la vela en curso (1 de cada 10 lo supera)
    est_high: float | None = None
    typ_low: float | None = None      # rango típico de la vela en curso (mediana)
    typ_high: float | None = None
    est_period: str = ""
    last_price: float | None = None   # último precio conocido, incluida la vela en curso
    atr: float | None = None
    ma_run: int = 0                   # velas seguidas que la media sube (+) o baja (−)
    by_break: bool = False            # la etapa 2 o 4 sale de la regla de ruptura del rango
    break_level: float | None = None  # techo (o suelo) del rango que se rompió
    power4: int | None = None         # etapa según el manual de Power4 (power4.py); 0 = rango
    power4_reason: str = ""
    power4_valid: bool | None = None  # E2/E4 que cumple su descripción; None en 0, 1 y 3
    power4_fails: list[str] = field(default_factory=list)   # qué falla, en corto, si está sin validar
    power4_up: float | None = None    # niveles de cambio de Power4 y cierre con el que se miden
    power4_down: float | None = None
    power4_close: float | None = None
    power4_since: str = ""            # vela en que empezó la etapa Power4
    power4_low: float | None = None   # mínimo y máximo desde entonces (mecha incluida)
    power4_high: float | None = None
    power4_date: str = ""             # vela con la que se mide (en el mensual, el mes en curso)
    power4_dates: dict = field(default_factory=dict)   # día de la vela de cada nivel: up, down, low, high
    provisional: "TimeframeResult | None" = None
    history: pd.DataFrame | None = field(default=None, repr=False)   # para el HTML
    candles: pd.DataFrame | None = field(default=None, repr=False)

    def to_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k not in ("history", "candles", "provisional")}
        d["provisional"] = self.provisional.to_dict() if self.provisional else None
        return {k: _jsonable(v) for k, v in d.items()}


def _jsonable(v):
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (np.floating, float)):
        return None if np.isnan(v) else round(float(v), 6)
    if isinstance(v, np.integer):
        return int(v)
    return v


STOCK_PREFIXES = ("accion:", "acción:")
PAIR_PREFIX = "par:"


def parse_symbol(raw: str) -> tuple[str, str]:
    """'BTC' → ('cripto', 'BTC'); 'accion:NVDA' → ('accion', 'NVDA'); 'par:ETH/BTC' → ('par', 'ETH/BTC')."""
    s = raw.strip()
    if s.lower().startswith(STOCK_PREFIXES):
        return "accion", s.split(":", 1)[1].strip().upper()
    if s.lower().startswith(PAIR_PREFIX):
        return "par", s.split(":", 1)[1].replace(" ", "").upper()
    return "cripto", s.upper()


@dataclass
class AssetResult:
    symbol: str                        # ticker sin prefijo: BTC, NVDA, SAN.MC, ETH/BTC
    timeframes: dict[str, TimeframeResult]
    error: str = ""
    kind: str = "cripto"               # "cripto" | "accion" | "par"
    token: dict | None = None          # token de Ondo de la acción, si cotiza
    liquidity: object = None           # liquidez.LiquidityResult (criptomonedas y pares)
    pool_report: object = None         # oportunidad.Report: neto real de cada ciclo (rentable o no)
    power4_lights: dict = field(default_factory=dict)   # semáforos Power4: {pareja: (luz, motivo)}

    @property
    def key(self) -> str:
        """Identificador en la lista y en el historial."""
        return f"{self.kind}:{self.symbol}" if self.kind in ("accion", "par") else self.symbol

    @property
    def title(self) -> str:
        return {"accion": f"{self.symbol} (acción)", "par": f"{self.symbol} (par)"}.get(self.kind, self.symbol)

    @property
    def file_stem(self) -> str:
        if self.kind == "par":
            return "par_" + self.symbol.replace("/", "-")
        return f"accion_{self.symbol}" if self.kind == "accion" else self.symbol

    @property
    def base(self) -> str:
        """Activo cuyo precio se mide: ETH en ETH/BTC; el propio símbolo en los demás."""
        return self.symbol.split("/")[0]

    @property
    def quote(self) -> str:
        """Moneda en que se mide el precio: BTC en ETH/BTC; USDC para criptomonedas sueltas."""
        return self.symbol.split("/")[1] if self.kind == "par" else "USDC"

    @property
    def last_price(self) -> float | None:
        daily = self.timeframes.get("1d")
        return daily.last_price if daily else None

    def to_dict(self) -> dict:
        return {"simbolo": self.symbol, "tipo": self.kind, "error": self.error or None,
                "token_ondo": _jsonable(self.token) if self.token else None,
                "marcos": {k: v.to_dict() for k, v in self.timeframes.items()},
                "power4_semaforos": {k: {"luz": v[0], "motivo": v[1]} for k, v in self.power4_lights.items()},
                "liquidez": self.liquidity.to_dict() if self.liquidity is not None else None}


def choose_ma(n_bars: int, cfg: TimeframeConfig) -> tuple[int | None, list[str]]:
    """Media a usar según el historial disponible, con aviso si se reduce."""
    if n_bars >= cfg.min_bars(cfg.ma):
        notes = []
        if n_bars < 3 * cfg.ma:
            notes.append(f"Historial corto: {n_bars} velas (< 3 × SMA{cfg.ma})")
        return cfg.ma, notes
    if cfg.ma_alt and n_bars >= cfg.min_bars(cfg.ma_alt):
        return cfg.ma_alt, [f"Solo {n_bars} velas: se usa SMA{cfg.ma_alt} en lugar de SMA{cfg.ma}"]
    return None, []


def _f(x):
    return None if x is None or pd.isna(x) else float(x)


def snapshot(hist: pd.DataFrame, cfg: TimeframeConfig, ma_len: int) -> TimeframeResult:
    """Resultado para la última vela de un histórico clasificado."""
    row = hist.iloc[-1]
    stage = int(row["stage"])
    if stage == 0:
        return TimeframeResult(cfg.key, cfg.label, "insuficiente", "datos insuficientes")
    confirm, invalid = levels(row)
    anchor = int(row["prior_anchor"])
    return TimeframeResult(
        timeframe=cfg.key, label=cfg.label, status="ok", ma_len=ma_len,
        candle_time=hist.index[-1].strftime("%Y-%m-%d"),
        stage=stage, stage_name=STAGE_NAMES[stage],
        scores={s: round(float(row[f"score_{s}"]), 1) for s in (1, 2, 3, 4)},
        confidence=_f(row["confidence"]), confidence_label=row["confidence_label"],
        transition=row["transition"],
        price=_f(row["close"]), ma=_f(row["ma"]),
        slope=_f(row["slope"]), slope_threshold=_f(row["flat_thr"]), slope_label=row["slope_label"],
        pct_above=_f(row["pct_above"]), crosses=int(row["crosses"]),
        structure=row["structure"],
        prior_change=_f(row["prior_chg"]),
        prior_since=hist.index[anchor].strftime("%Y-%m-%d") if anchor >= 0 else "",
        range_top=_f(row["range_top"]), range_bottom=_f(row["range_bottom"]),
        volume_ratio=_f(row["vol_ratio"]), breakout=row["breakout"],
        atr=_f(row["atr"]), ma_run=int(row["ma_run"]),
        by_break=bool(row["by_break"]),
        break_level=_f(row["break_up"] if stage == 2 else row["break_dn"]) if row["by_break"] else None,
        confirm_level=_f(confirm), invalid_level=_f(invalid),
    )


def analyze_candles(candles: Candles, cfg: TimeframeConfig, provisional: bool = False) -> TimeframeResult:
    df = candles.df
    ma_len, notes = choose_ma(len(df), cfg)
    if ma_len is None:
        need = cfg.min_bars(cfg.ma_alt or cfg.ma)
        return TimeframeResult(cfg.key, cfg.label, "insuficiente",
                               f"datos insuficientes: {len(df)} velas cerradas, hacen falta {need}",
                               notes=candles.notes, source=candles.source, candles=df)
    hist = classify(df, cfg, ma_len)
    res = snapshot(hist, cfg, ma_len)
    res.notes = candles.notes + notes
    res.source = candles.source
    res.history, res.candles = hist, df
    res.last_price = _f(candles.current["close"]) if candles.current is not None else res.price
    _set_power4(res, power4.evaluate(df, candles.current if cfg.key in power4.LIVE else None))
    if res.status == "ok":
        low, high = expected_range(df, hist["atr"], RANGE_QUANTILE, cfg.range_lookback)
        res.est_low, res.est_high, res.est_period = _f(low), _f(high), cfg.period_name
        low, high = expected_range(df, hist["atr"], RANGE_QUANTILE_TYPICAL, cfg.range_lookback)
        res.typ_low, res.typ_high = _f(low), _f(high)
    if provisional and candles.current is not None:
        cur = pd.concat([df, candles.current.to_frame().T.astype(float)])
        res.provisional = snapshot(classify(cur, cfg, ma_len), cfg, ma_len)
        res.provisional.label = f"{cfg.label} (PROVISIONAL)"
    return res


def _set_power4(res: "TimeframeResult", ev: dict | None) -> None:
    res.power4, res.power4_reason, res.power4_valid, res.power4_fails = (
        (None, "", None, []) if ev is None else (ev["stage"], ev["reason"], ev["valid"], ev.get("fails", [])))
    res.power4_up, res.power4_down, res.power4_close = (
        (None, None, None) if ev is None else (ev.get("up"), ev.get("down"), ev.get("close")))
    res.power4_since, res.power4_low, res.power4_high, res.power4_date = (
        ("", None, None, "") if ev is None else
        (ev.get("since", ""), ev.get("low"), ev.get("high"), ev.get("date", "")))


def _power4_month_to_date(results: dict) -> None:
    """Power4 mensual como MetaPro: el mes en curso cuenta hasta el último cierre diario (su «Cierre
    Mensual» es el cierre de ayer), no hasta el precio de este momento."""
    m, d = results.get("1M"), results.get("1d")
    if m is None or d is None or m.status != "ok" or d.candles is None or m.candles is None or not len(d.candles):
        return
    month = m.candles.index[-1] + pd.DateOffset(months=1)   # apertura del mes en curso
    days = d.candles[d.candles.index >= month]
    if days.empty:
        cur = None
    else:
        cur = pd.Series({"open": days["open"].iloc[0], "high": days["high"].max(), "low": days["low"].min(),
                         "close": days["close"].iloc[-1], "volume": days["volume"].sum()}, name=month)
    _set_power4(m, power4.evaluate(m.candles, cur))


_MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def _level_day(level: float, col: str, *frames) -> str:
    """Día de la última vela cuya mecha (máximo o mínimo) marca el nivel: «5-dic-2026». Se busca
    primero en las velas diarias, para dar el día exacto también en el semanal y el mensual."""
    for df in frames:
        if df is None or col not in df or not len(df):
            continue
        hit = df.index[np.isclose(df[col].to_numpy(dtype=float), level, rtol=1e-9, atol=0)]
        if len(hit):
            t = hit[-1]
            return f"{t.day}-{_MESES[t.month - 1]}-{t.year}"
    return ""


def _power4_level_dates(results: dict) -> None:
    """Fecha de cada nivel Power4 (disparadores y extremos de la etapa), para ver de un vistazo
    cuándo dos marcos señalan la misma vela."""
    d = results.get("1d")
    days = d.candles if d is not None and d.status == "ok" else None
    for r in results.values():
        if r.status != "ok" or r.power4 is None:
            continue
        r.power4_dates = {k: day for k, col, lvl in (
            ("up", "high", r.power4_up), ("down", "low", r.power4_down),
            ("low", "low", r.power4_low), ("high", "high", r.power4_high))
            if lvl is not None and (day := _level_day(lvl, col, days, r.candles))}


def analyze_symbol(symbol: str, provisional: bool = True,
                   fetch: Callable | None = None) -> AssetResult:
    """Analiza un activo: 'BTC' (cripto, vía exchanges), 'accion:NVDA' (bolsa, vía Yahoo) o
    'par:ETH/BTC' (precio de un criptoactivo en otro, en la orientación en que cotiza el par)."""
    kind, ticker = parse_symbol(symbol)
    if kind == "par":
        base, quote = ticker.split("/")
        base, quote = canonical_pair(base, quote) if fetch is None else (base, quote)
        ticker = f"{base}/{quote}"
        fetch = fetch or (lambda t, cfg: fetch_pair_candles(base, quote, cfg))
    fetch = fetch or (fetch_stock_candles if kind == "accion" else fetch_candles)
    results = {}
    errors = []
    for key in ORDER:
        cfg = TIMEFRAMES[key]
        try:
            candles = fetch(ticker, cfg)
        except DataError as e:
            results[key] = TimeframeResult(key, cfg.label, "error", str(e))
            errors.append(str(e))
            continue
        results[key] = analyze_candles(candles, cfg, provisional)
    _power4_month_to_date(results)
    _power4_level_dates(results)
    error = errors[0] if len(errors) == len(ORDER) else ""
    asset = AssetResult(ticker, results, error, kind)
    asset.power4_lights = power4.lights({k: (r.power4, r.power4_valid) for k, r in results.items()
                                         if r.status == "ok"})
    if kind == "accion" and not error:
        asset.token = fetch_ondo_token(ticker)
        if asset.token and asset.last_price:
            asset.token["diferencia"] = asset.token["precio"] / asset.last_price - 1
    return asset
