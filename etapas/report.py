"""Salida: tabla de consola, resumen de alineación, JSON y HTML (Plotly)."""
import html
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from . import power4
from .analysis import AssetResult, TimeframeResult
from .classifier import STAGE_NAMES
from .config import DISCLAIMER, ORDER
from .contexto import MarketContext, fng_history, fomc_notes, headlines_for, next_fomc
from .explain import KEY_ZONE_NOTE, KEY_ZONE_TITLE, key_zone, meaning
from .report_liquidez import (LIQ_CSS, index_cell, liquidity_html, liquidity_text, positions_html,
                              watches_html)
from .report_panel import PANEL_CSS, matrix_html, pool_verdict_html, range_bars_html

STAGE_COLORS = {1: "#2563eb", 2: "#16a34a", 3: "#eab308", 4: "#dc2626"}
HEADERS = ["Marco", "Etapa", "Si cerrara hoy", "Power4", "Confianza", "Transición", "Cierre de referencia",
           "Media clave", "Pendiente",
           "Estructura", "Nivel que confirma", "Nivel que invalida",
           "Mín. típico", "Máx. típico", "Mín. extremo", "Máx. extremo"]
RANGE_NOTE = ("Mín./máx. típico: hasta dónde suele llegar el precio en una vela normal (la mitad de "
              "las velas va más allá). Mín./máx. extremo: solo 1 de cada 10 velas lo supera. Ambos, "
              "para la vela en curso (hoy, esta semana, este mes), desde el último cierre y con la "
              "volatilidad actual. Indican cuánto se mueve, no hacia dónde.")


def fmt_price(x) -> str:
    if x is None or pd.isna(x):
        return "—"
    if abs(x) >= 1000:
        return f"{x:,.0f}"
    if abs(x) >= 1:
        return f"{x:,.2f}"
    return f"{x:.4g}"


def fmt_pct(x, sign: bool = True) -> str:
    if x is None or pd.isna(x):
        return "—"
    return f"{x:+.1%}" if sign else f"{x:.0%}"


_MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
           "octubre", "noviembre", "diciembre"]


def ref_label(r: TimeframeResult) -> str:
    """De qué vela cerrada sale el cierre de referencia: 'cierre de agosto', 'semana del 21/09'..."""
    d = pd.Timestamp(r.candle_time)
    if r.timeframe == "1M":
        return f"cierre de {_MONTHS[d.month - 1]}"
    if r.timeframe == "1w":
        return f"semana del {d:%d/%m}"
    return f"cierre del {d:%d/%m}"


def provisional_text(r: TimeframeResult) -> str:
    p = r.provisional
    if p is None or p.status != "ok":
        return "—"
    return f"{p.stage} · {p.stage_name}" + (f" ({p.transition})" if p.transition else "")


def divergence_text(r: TimeframeResult) -> str | None:
    """Aviso de discrepancia entre la etapa de Weinstein y la de Power4 en un marco."""
    if r.status != "ok":
        return None
    return power4.divergence(r.stage, r.power4, r.price, r.invalid_level, r.power4_valid)


def divergences(asset: AssetResult) -> list[tuple[TimeframeResult, str]]:
    return [(r, d) for k in ORDER if (d := divergence_text(r := asset.timeframes[k]))]


def power4_text(r: TimeframeResult) -> str:
    if r.power4 is None:
        return "—"
    extra = f" ({d})" if (d := power4.weak_detail(r.power4, r.power4_valid, r.power4_fails)) else ""
    if c := power4_change(r):
        extra += f" · {c}"
    return f"{r.power4} · {power4.stage_name(r.power4, r.power4_valid)}{extra}"


def power4_change(r: TimeframeResult) -> str:
    """«a E3: −1.1%»: el cambio de etapa de Power4 más cercano y cuánto le falta al precio."""
    return power4.change_text(r.power4, r.power4_close, r.power4_up, r.power4_down)


POWER4_NOTE = ("Power4: la etapa según el manual de Power 4, para comparar (ciclo 1 → 2 → 3 → 4 sin saltos, "
               "cambios solo a cierre sobre máximos y mínimos relevantes de 3 velas a cada lado, y "
               "cancelación de una base o un techo que fallan). Una E2 o E4 «débil» (sin validar) no cumple aún "
               "su descripción: pide el 95 % de cierres al lado correcto de la SMA20, más del 50 % de velas de "
               "su color y pivotes en orden, y al lado se ve qué falla y en cuánto. No cuenta para el semáforo de largo plazo (el swing no exige validez). Como MetaPro, en el mensual cuenta la vela "
               "en curso.")


def power4_lights_text(asset: AssetResult) -> list[str]:
    """Semáforos Power4: largo plazo (mensual + semanal) y swing (semanal + diario)."""
    return [f"Semáforo {power4.PAIR_NAMES[k].lower()}: {light} ({why})"
            for k, (light, why) in asset.power4_lights.items()]


def table_row(r: TimeframeResult) -> list[str]:
    if r.status != "ok":
        return [r.label, r.message if r.status == "insuficiente" else "error"] + [""] * (len(HEADERS) - 2)
    return [
        r.label,
        f"{r.stage} · {r.stage_name}",
        provisional_text(r),
        power4_text(r),
        f"{r.confidence_label} ({r.confidence:.0f})",
        r.transition or "—",
        f"{fmt_price(r.price)} ({ref_label(r)})",
        f"SMA{r.ma_len} {fmt_price(r.ma)}",
        f"{fmt_pct(r.slope)} {r.slope_label}"
        + (f" (umbral ±{r.slope_threshold:.1%})" if r.slope_label == "plana" and r.slope_threshold else ""),
        r.structure,
        fmt_price(r.confirm_level),
        fmt_price(r.invalid_level),
        fmt_price(r.typ_low),
        fmt_price(r.typ_high),
        fmt_price(r.est_low),
        fmt_price(r.est_high),
    ]


def render_table(rows: list[list[str]]) -> str:
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(HEADERS)]
    line = lambda cells: "| " + " | ".join(c.ljust(w) for c, w in zip(cells, widths)) + " |"
    sep = "|-" + "-|-".join("-" * w for w in widths) + "-|"
    return "\n".join([line(HEADERS), sep, *(line(r) for r in rows)])


def detail_line(r: TimeframeResult) -> str:
    """Métricas que justifican la etapa."""
    if r.status != "ok":
        return f"  {r.label}: {r.message}"
    prior = (f"{fmt_pct(r.prior_change)} en la media, vigente hasta {r.prior_since}"
             if r.prior_since else "sin tendencia previa significativa")
    vol = f"{r.volume_ratio:.1f}×" if r.volume_ratio is not None else "—"
    brk = f", ruptura {r.breakout} del rango" if r.breakout else ""
    scores = " ".join(f"E{s}:{v:.0f}" for s, v in r.scores.items())
    return (f"  {r.label} ({r.candle_time}): pendiente {fmt_pct(r.slope)} vs umbral "
            f"±{r.slope_threshold:.1%} → {r.slope_label} · {fmt_pct(r.pct_above, False)} de cierres "
            f"sobre la media, {r.crosses} cruces · estructura {r.structure} · tendencia previa {prior} · "
            f"rango {fmt_price(r.range_bottom)}–{fmt_price(r.range_top)} · volumen {vol} su media{brk} · "
            f"puntuaciones {scores}{_range_text(r)}")


def _range_text(r: TimeframeResult) -> str:
    if r.est_low is None or r.est_high is None or not r.price:
        return ""
    typ = ""
    if r.typ_low is not None and r.typ_high is not None:
        typ = (f" · rango típico {r.est_period}: {fmt_price(r.typ_low)}–{fmt_price(r.typ_high)} "
               f"({(r.typ_low / r.price - 1):+.1%} / {(r.typ_high / r.price - 1):+.1%})")
    return typ + (f" · rango extremo {r.est_period}: {fmt_price(r.est_low)}–{fmt_price(r.est_high)} "
                  f"({(r.est_low / r.price - 1):+.1%} / {(r.est_high / r.price - 1):+.1%})")


def _stage_text(r: TimeframeResult) -> str:
    return r.transition if r.transition else str(r.stage)


_CONTEXT = {
    1: "el contexto mensual es de base, todavía sin tendencia de fondo",
    2: "el contexto mensual es alcista, lo que respalda las subidas",
    3: "el contexto mensual es de distribución, con riesgo de techo de fondo",
    4: "el contexto mensual es bajista, lo que resta fiabilidad a las subidas",
}

_ALIGNED = {
    1: "El activo construye base en todos los plazos: aún no hay tendencia; la señal sería la "
       "ruptura del techo del rango.",
    2: "Tendencia alcista en todos los plazos: contexto, tendencia principal y momento coinciden.",
    3: "Posible techo en todos los plazos: la subida pierde impulso; vigilar la pérdida del soporte.",
    4: "Tendencia bajista en todos los plazos: contexto desfavorable para compras.",
}


def _main_vs_timing(w: int, d: int) -> str:
    if w == 2:
        return {2: "La tendencia principal (semanal) y el momento (diario) son alcistas.",
                1: "La tendencia principal es alcista y el diario consolida: la entrada llegaría "
                   "con la ruptura del rango diario.",
                3: "La tendencia principal es alcista, pero el diario pierde impulso: el momento "
                   "de entrada no acompaña.",
                4: "La tendencia principal es alcista, pero el diario está en corrección."}[d]
    if w == 4:
        return {2: "Rebote de corto plazo (diario) dentro de una tendencia principal bajista.",
                1: "La tendencia principal es bajista y el diario lateraliza: posible freno de la caída.",
                3: "La tendencia principal es bajista y el diario forma un techo: el rebote se agota.",
                4: "La tendencia principal y el momento son bajistas."}[d]
    if w == 1:
        return ("El semanal forma base y el diario ya sube: posible inicio de tendencia si el "
                "semanal rompe su rango." if d == 2 else
                "El semanal forma base: aún no hay tendencia principal definida.")
    return ("El semanal muestra distribución y el diario ya cae: riesgo de paso a etapa 4."
            if d == 4 else "El semanal muestra distribución: la subida pierde fuerza.")


def alignment_state(asset: AssetResult) -> tuple[str, str]:
    """(estado de alineación, frase que lo interpreta). Estado vacío si faltan marcos."""
    ok = {k: r for k, r in asset.timeframes.items() if r.status == "ok"}
    if len(ok) < 2:
        return "", "No hay marcos suficientes para evaluar la alineación."
    stages = [ok[k].stage for k in ORDER if k in ok]
    in_transition = any(ok[k].transition for k in ok)
    if len(set(stages)) == 1 and not in_transition:
        state = f"ALINEADOS en etapa {stages[0]}"
    elif len(set(stages)) == 1:
        state = f"ALINEADOS en etapa {stages[0]}, con transición en curso"
    elif len(set(stages)) == 2 and len(stages) == 3:
        state = "PARCIALMENTE ALINEADOS"
    else:
        state = "EN CONFLICTO"
    sentence = ""
    if len(set(stages)) == 1:
        sentence = _ALIGNED[stages[0]]
    elif "1w" in ok and "1d" in ok:
        sentence = _main_vs_timing(ok["1w"].stage, ok["1d"].stage)
        if "1M" in ok and ok["1M"].stage != ok["1w"].stage:
            sentence += f" Además, {_CONTEXT[ok['1M'].stage]}."
    return state, sentence


def alignment_summary(asset: AssetResult) -> str:
    tfs = asset.timeframes
    ok = [k for k in ORDER if tfs[k].status == "ok"]
    lines = ["Alineación (mensual = contexto, semanal = tendencia principal, diario = momento de entrada):"]
    state, sentence = alignment_state(asset)
    if not state:
        lines.append(f"  {sentence}")
        return "\n".join(lines)
    parts = [f"{tfs[k].label.lower()} {_stage_text(tfs[k])}" for k in ok]
    lines.append(f"  {state}: " + ", ".join(parts) + ".")
    if sentence:
        lines.append("  " + sentence)
    missing = [tfs[k].label for k in ORDER if k not in ok]
    if missing:
        lines.append(f"  (Sin datos válidos en: {', '.join(missing)})")
    return "\n".join(lines)


def token_text(asset: AssetResult) -> str:
    """Línea con el token de Ondo de una acción (vacía para criptomonedas)."""
    if asset.kind != "accion" or asset.error:
        return ""
    t = asset.token
    if not t:
        return "Token Ondo: no cotiza en MEXC ni BingX (o no se pudo consultar)."
    diff = ""
    if t.get("diferencia") is not None:
        diff = f" · {t['diferencia']:+.2%} frente a la acción ({fmt_price(asset.last_price)})"
    return f"Token Ondo {t['token']}: {fmt_price(t['precio'])} en {t['exchange'].upper()}{diff}"


def render_text(asset: AssetResult) -> str:
    out = [f"\n=== {asset.title} ===", f"Precio actual: {fmt_price(asset.last_price)}"]
    if token_text(asset):
        out.append(token_text(asset))
    if asset.error:
        out.append(f"ERROR: {asset.error}")
        return "\n".join(out)
    rows = []
    for k in ORDER:
        r = asset.timeframes[k]
        rows.append(table_row(r))
    out.append(render_table(rows))
    out.append(RANGE_NOTE)
    out.append("")
    out.append("Qué significa:")
    out.extend(f"  {asset.timeframes[k].label}: {meaning(asset.timeframes[k], asset.kind)}" for k in ORDER)
    out.append("")
    out.append(POWER4_NOTE)
    out.extend(f"  {r.label}: {power4_text(r)}. {r.power4_reason}" for k in ORDER
               if (r := asset.timeframes[k]).power4 is not None)
    out.extend(f"  {t}" for t in power4_lights_text(asset))
    out.extend(f"⚠ {r.label}: {d}" for r, d in divergences(asset))
    zone = key_zone(asset)
    if zone:
        out.append("")
        out.append(f"⚠ {KEY_ZONE_TITLE.upper()}")
        out.extend(f"  · {z}" for z in zone)
        out.append(f"  ({KEY_ZONE_NOTE})")
    out.append("")
    out.append("Métricas:")
    out.extend(detail_line(asset.timeframes[k]) for k in ORDER)
    notes = [f"  [{asset.timeframes[k].label}] {n}" for k in ORDER for n in asset.timeframes[k].notes]
    errors = [f"  [{asset.timeframes[k].label}] {asset.timeframes[k].message}"
              for k in ORDER if asset.timeframes[k].status == "error"]
    if notes or errors:
        out.append("Avisos:")
        out.extend(notes + errors)
    sources = sorted({r.source for r in asset.timeframes.values() if r.source})
    if sources:
        out.append(f"Fuente: {', '.join(sources)} · solo velas cerradas")
    out.append("")
    out.append(alignment_summary(asset))
    if asset.liquidity is not None:
        out.append(liquidity_text(asset.liquidity))
    return "\n".join(out)


def _asset_json(a: AssetResult) -> dict:
    d = a.to_dict() | {"alineacion": alignment_summary(a), "zona_clave": key_zone(a)}
    for k, tf in d["marcos"].items():
        tf["que_significa"] = meaning(a.timeframes[k], a.kind)
    return d


def render_json(assets: list[AssetResult]) -> str:
    payload = {
        "activos": [_asset_json(a) for a in assets],
        "aviso": DISCLAIMER,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- HTML

def _stage_runs(hist: pd.DataFrame):
    """Tramos consecutivos con la misma etapa: (inicio, fin, etapa)."""
    st = hist["stage"]
    runs, start = [], 0
    for i in range(1, len(st) + 1):
        if i == len(st) or st.iloc[i] != st.iloc[start]:
            if st.iloc[start]:
                end = hist.index[i] if i < len(st) else hist.index[-1]
                runs.append((hist.index[start], end, int(st.iloc[start])))
            start = i
    return runs


def _log_y(price: float) -> float:
    """Posición de una etiqueta sobre un eje logarítmico. Plotly espera log10(precio) en las
    anotaciones de ejes 'log' (las líneas horizontales, en cambio, van en precio)."""
    return float(np.log10(price))


def build_figure(asset: AssetResult):
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    keys = [k for k in ORDER if asset.timeframes[k].history is not None]
    titles = []
    for k in keys:
        r = asset.timeframes[k]
        trans = f" · en transición {r.transition}" if r.transition else ""
        titles.append(f"{r.label}: etapa {r.stage} ({r.stage_name}) · confianza "
                      f"{r.confidence_label}{trans}")
    fig = make_subplots(rows=len(keys), cols=1, subplot_titles=titles, vertical_spacing=0.07)
    for i, k in enumerate(keys, start=1):
        r = asset.timeframes[k]
        c, h = r.candles, r.history
        fig.add_trace(go.Candlestick(x=c.index, open=c["open"], high=c["high"], low=c["low"],
                                     close=c["close"], name=f"{r.label}", showlegend=False),
                      row=i, col=1)
        fig.add_trace(go.Scatter(x=h.index, y=h["ma"], name=f"SMA{r.ma_len}",
                                 line=dict(color="#7c3aed", width=1.6), showlegend=False),
                      row=i, col=1)
        for x0, x1, s in _stage_runs(h):
            fig.add_vrect(x0=x0, x1=x1, fillcolor=STAGE_COLORS[s], opacity=0.15,
                          line_width=0, layer="below", row=i, col=1)
        # (precio, etiqueta, color, estilo, grosor, lado de la etiqueta). El rango típico lleva la
        # etiqueta a la izquierda para no pisarse con las demás, que van a la derecha.
        levels = [(r.confirm_level, f"Confirma {fmt_price(r.confirm_level)}", "#16a34a", "dash", 2.2, 1),
                  (r.invalid_level, f"Invalida {fmt_price(r.invalid_level)}", "#dc2626", "dash", 2.2, 1),
                  (r.est_low, f"Mín. extremo {r.est_period} {fmt_price(r.est_low)}", "#475569", "dot", 1.4, 1),
                  (r.est_high, f"Máx. extremo {r.est_period} {fmt_price(r.est_high)}", "#475569", "dot", 1.4, 1),
                  (r.typ_low, f"Mín. típico {r.est_period} {fmt_price(r.typ_low)}", "#0284c7", "dot", 1.6, 0),
                  (r.typ_high, f"Máx. típico {r.est_period} {fmt_price(r.typ_high)}", "#0284c7", "dot", 1.6, 0)]
        axis = "" if i == 1 else str(i)
        for y, text, color, dash, width, side in levels:
            if y is None or y <= 0:
                continue
            fig.add_hline(y=y, line_dash=dash, line_color=color, line_width=width, row=i, col=1)
            fig.add_annotation(text=text, x=side, xref=f"x{axis} domain", xanchor="right" if side else "left",
                               y=_log_y(y), yref=f"y{axis}", yanchor="bottom", showarrow=False,
                               font=dict(size=11, color=color), bgcolor="rgba(255,255,255,0.8)")
        fig.update_xaxes(rangeslider_visible=False, row=i, col=1)
        fig.update_yaxes(type="log", row=i, col=1)
    # Leyenda de colores de etapa
    for s, color in STAGE_COLORS.items():
        fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name=f"Etapa {s} · {STAGE_NAMES[s]}",
                                 marker=dict(size=12, color=color, symbol="square")))
    fig.add_trace(go.Scatter(x=[None], y=[None], mode="lines", name="Media clave",
                             line=dict(color="#7c3aed")))
    fig.update_layout(height=430 * len(keys), template="plotly_white",
                      legend=dict(orientation="h", y=1.02, x=0, yanchor="bottom"),
                      margin=dict(l=50, r=30, t=90, b=30))
    return fig


def context_html(asset: AssetResult, ctx: MarketContext | None) -> str:
    """Sección «Contexto de mercado»: titulares, sentimiento y Reserva Federal. No toca la etapa."""
    if ctx is None:
        return ""
    parts = ['<div class="context"><h2>Contexto de mercado</h2>'
             '<p class="muted">Información complementaria: no modifica la etapa ni los niveles, que '
             'salen solo del análisis técnico. Una noticia no explica por sí sola un movimiento y a '
             'menudo llega después de que el precio se haya movido.</p>']
    notes = fomc_notes(ctx, asset)
    if notes:
        parts.append('<div class="keyzone">' + "".join(f"<p>📅 {html.escape(n)}</p>" for n in notes) + "</div>")
    heads = headlines_for(ctx, asset.symbol, asset.kind)
    parts.append(f"<h3>Titulares recientes (últimos 7 días)</h3>")
    if heads:
        parts.append("<ul>" + "".join(
            f'<li><span class="muted">{h.when:%d/%m %H:%M} · {html.escape(h.source)}</span> '
            f'<a href="{html.escape(h.link)}" target="_blank" rel="noopener">{html.escape(h.title)}</a></li>'
            for h in heads) + "</ul>")
    elif ctx.sources_ok:
        parts.append(f"<p>No hay titulares sobre {html.escape(asset.symbol)} en las fuentes consultadas "
                     f"esta semana.</p>")
    if ctx.sources_failed:
        parts.append(f'<p class="muted">Fuentes no disponibles hoy: {", ".join(ctx.sources_failed)}.</p>')
    parts.append(f'<p class="muted">Fuentes: {", ".join(ctx.sources_ok) or "ninguna disponible"} '
                 f'(en inglés). Filtradas por nombre o ticker; puede colarse alguna noticia que solo lo '
                 f'menciona de pasada.</p>')
    parts.append("<h3>Sentimiento del mercado cripto</h3>")
    if ctx.fng:
        f = ctx.fng
        past = "; ".join(f"{label}, {v} ({c})" for label, v, c in fng_history(f))
        parts.append(f"<p>Índice de miedo y codicia: <b>{f['hoy']} ({f['clase']})</b>"
                     f"{'; ' + past if past else ''}. Escala de 0 (miedo extremo) a 100 (codicia "
                     f"extrema). Mide el ánimo general del mercado cripto, no el de cada moneda. Los "
                     f"extremos suelen coincidir con excesos, pero no marcan el momento de un giro.</p>")
    else:
        parts.append("<p>No disponible hoy.</p>")
    parts.append("<h3>Reserva Federal (EE. UU.)</h3>")
    nxt = next_fomc(ctx)
    if nxt:
        a, b = nxt
        days = (b - ctx.today).days
        parts.append(f"<p>Próxima reunión: <b>{a:%d/%m}–{b:%d/%m/%Y}</b> (decisión en {days} días). "
                     f"Sus decisiones sobre los tipos de interés mueven los mercados, cripto incluido.</p>")
    else:
        parts.append("<p>Calendario no disponible hoy.</p>")
    parts.append("</div>")
    return "".join(parts)


def write_html(asset: AssetResult, out_dir: Path, index_link: bool = False,
               context: MarketContext | None = None) -> Path | None:
    if asset.error or all(r.history is None for r in asset.timeframes.values()):
        return None
    fig = build_figure(asset)
    rows = [table_row(asset.timeframes[k]) for k in ORDER]
    meanings = [meaning(asset.timeframes[k], asset.kind) for k in ORDER]
    # Orden de lectura: lo importante primero (se ve sin desplazar la tabla), el detalle técnico después
    first = ["Marco", "Etapa", "Si cerrara hoy", "Power4", "Qué significa", "Mín. típico", "Máx. típico",
             "Mín. extremo", "Máx. extremo", "Nivel que confirma", "Nivel que invalida"]
    heads = first + [h for h in HEADERS if h not in first]
    thead = "".join(f"<th>{html.escape(h)}</th>" for h in heads)
    tbody = ""
    for k, r, m in zip(ORDER, rows, meanings):
        tf = asset.timeframes[k]
        values = dict(zip(HEADERS, r)) | {"Qué significa": m}
        cells = []
        for h in heads:
            if h == "Qué significa":
                cells.append(f'<td class="meaning">{html.escape(values[h])}</td>')
            elif h == "Etapa" and tf.status == "ok":
                cells.append(f"<td>{stage_chip(tf.stage, tf.stage_name, tf.transition)}</td>")
            elif h == "Si cerrara hoy" and tf.provisional is not None and tf.provisional.status == "ok":
                p = tf.provisional
                cells.append(f'<td class="prov">{stage_chip(p.stage, p.stage_name, p.transition)}</td>')
            elif h == "Power4" and tf.power4 is not None:
                cells.append(f'<td title="{html.escape(tf.power4_reason)}">{power4_chip(tf.power4)}</td>')
            else:
                cls = "typ" if "típico" in h else "est" if "extremo" in h else ""
                cells.append(f'<td class="{cls}">{html.escape(values[h])}</td>')
        tbody += "<tr>" + "".join(cells) + "</tr>"
    zone = key_zone(asset)
    zone_html = "".join(f'<div class="keyzone"><b>⚠ {html.escape(r.label)}</b>: {html.escape(d)}</div>'
                        for r, d in divergences(asset))
    if zone:
        items = "".join(f"<li>{html.escape(z)}</li>" for z in zone)
        zone_html += (f'<div class="keyzone"><b>⚠ {html.escape(KEY_ZONE_TITLE)}</b><ul>{items}</ul>'
                     f'<p>{html.escape(KEY_ZONE_NOTE)}</p></div>')
    details = "".join(f"<li>{html.escape(detail_line(asset.timeframes[k]).strip())}</li>" for k in ORDER)
    p4 = "".join(f"<li><b>{html.escape(r.label)}</b>: {html.escape(power4_text(r))}. "
                 f"{html.escape(r.power4_reason)}</li>" for k in ORDER
                 if (r := asset.timeframes[k]).power4 is not None)
    p4 += "".join(f"<li>{html.escape(t)}</li>" for t in power4_lights_text(asset))
    summary = html.escape(alignment_summary(asset)).replace("\n", "<br>")
    back = ('<p><a href="index.html">← Todos los activos</a> · '
            '<a href="guia.html">Guía: qué significa cada dato</a></p>') if index_link else ""
    token_html = f'<p class="note">{html.escape(token_text(asset))}</p>' if token_text(asset) else ""
    page = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Etapas {html.escape(asset.title)}</title>
<style>
 body {{ font-family: system-ui, sans-serif; margin: 24px; color: #111; background: #fff; }}
 table {{ border-collapse: collapse; font-size: 14px; margin: 12px 0; }}
 th, td {{ border: 1px solid #ddd; padding: 6px 10px; text-align: left; white-space: nowrap; }}
 td.meaning {{ white-space: normal; min-width: 280px; max-width: 380px; font-size: 13px; }}
 td.typ {{ background: #e0f2fe; font-weight: 600; }}
 td.prov {{ opacity: 0.8; font-style: italic; }}
 .chip {{ display: inline-block; min-width: 18px; text-align: center; color: #fff; border-radius: 4px;
          font-weight: 600; padding: 0 5px; margin-right: 4px; font-style: normal; }}
 .trans {{ background: #ede9fe; color: #5b21b6; border-radius: 4px; padding: 0 4px; font-size: 12px; }}
 .now {{ font-size: 18px; margin: 4px 0 10px; }}
 .now small {{ color: #666; font-size: 12px; }}
 td.est {{ background: #f1f5f9; }}
 .keyzone {{ background: #fffbeb; border: 1px solid #f59e0b; border-left: 6px solid #f59e0b;
             border-radius: 6px; padding: 10px 14px; margin: 12px 0; }}
 .keyzone ul {{ margin: 6px 0; padding-left: 20px; }}
 .keyzone li {{ margin: 4px 0; font-size: 14px; }}
 .keyzone p {{ color: #78350f; font-size: 12px; margin: 4px 0 0; }}
 th {{ background: #f4f4f5; }}
 .wrap {{ overflow-x: auto; }}
 li {{ font-size: 13px; margin: 4px 0; }}
 .note {{ color: #555; font-size: 12px; margin: 0 0 12px; }}
 .context {{ border-top: 2px solid #e5e7eb; margin-top: 18px; }}
 .context h2 {{ font-size: 20px; margin-bottom: 4px; }} .context h3 {{ font-size: 15px; margin: 14px 0 4px; }}
 .context li {{ margin: 4px 0; font-size: 14px; }} .muted {{ color: #666; font-size: 12px; }}
 .summary {{ background: #f8fafc; border-left: 4px solid #7c3aed; padding: 10px 14px; }}
 .disclaimer {{ color: #666; font-size: 13px; margin-top: 24px; }}
{LIQ_CSS}
{PANEL_CSS}
</style></head><body>
{back}<h1>Etapas de Weinstein · {html.escape(asset.title)}</h1>
<p class="now">Precio actual: <b>{fmt_price(asset.last_price)}</b>
<small>· {pd.Timestamp.now(tz="UTC"):%d/%m/%Y %H:%M} UTC · la etapa oficial usa solo velas cerradas
(columna «Cierre de referencia»); «Si cerrara hoy» es provisional</small></p>
{token_html}
{pool_verdict_html(asset, pool_link())}
{range_bars_html(asset)}
<h2>Detalle por marco</h2>
<div class="wrap"><table><thead><tr>{thead}</tr></thead><tbody>{tbody}</tbody></table></div>
<p class="note">{html.escape(RANGE_NOTE)}</p>
{zone_html}
<p class="summary">{summary}</p>
{liquidity_html(asset.liquidity, asset.pool_report)}
{context_html(asset, context)}
<details><summary>Métricas que justifican cada etapa</summary><ul>{details}</ul></details>
<details><summary>Power4 (manual): por qué está en cada etapa y semáforos</summary><p class="muted">{html.escape(POWER4_NOTE)}</p><ul>{p4}</ul></details>
{fig.to_html(full_html=False, include_plotlyjs="cdn")}
<p class="disclaimer">{DISCLAIMER}</p>
</body></html>"""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"etapas_{asset.file_stem}.html"
    path.write_text(page, encoding="utf-8")
    return path


# ---------------------------------------------------------------- índice de la rutina

_ALIGN_COLORS = {"ALINEADOS": "#16a34a", "PARCIALMENTE": "#ca8a04", "EN CONFLICTO": "#dc2626"}


def stage_chip(stage: int, name: str, transition: str = "", small: bool = False) -> str:
    """Etiqueta de color de la etapa (1 azul, 2 verde, 3 amarillo, 4 rojo)."""
    size = ' style="font-size:12px"' if small else ""
    trans = f' <span class="trans">{html.escape(transition)}</span>' if transition else ""
    return (f'<span{size}><span class="chip" style="background:{STAGE_COLORS[stage]}">{stage}</span>'
            f'{html.escape(name)}{trans}</span>')


def power4_chip(stage: int, small: bool = False) -> str:
    """Etiqueta de la etapa Power4, con los colores de Weinstein (gris para «Rango»)."""
    return stage_chip(stage, power4.NAMES[stage], small=small) if stage else (
        f'<span><span class="chip" style="background:#9ca3af">–</span>{power4.NAMES[0]}</span>')


def _stage_cell(r: TimeframeResult) -> str:
    if r.status != "ok":
        return f'<td class="muted">{html.escape(r.message if r.status == "insuficiente" else "error")}</td>'
    prov = ""
    if r.provisional is not None and r.provisional.status == "ok":
        p = r.provisional
        prov = f'<br><span class="muted">si cerrara hoy:</span> {stage_chip(p.stage, p.stage_name, p.transition, small=True)}'
    if r.power4 is not None:
        prov += f'<br><span class="muted" title="{html.escape(r.power4_reason)}">Power4:</span> {power4_chip(r.power4, small=True)}'
        if c := power4_change(r):
            prov += f' <span class="muted">{html.escape(c)}</span>'
    return (f'<td>{stage_chip(r.stage, r.stage_name, r.transition)}{prov}'
            f'<br><span class="muted">cierre de referencia {fmt_price(r.price)} ({ref_label(r)}) · '
            f'confianza {r.confidence_label} · '
            f'confirma {fmt_price(r.confirm_level)} · invalida {fmt_price(r.invalid_level)}<br>'
            f'rango {html.escape(r.est_period)}: típico {fmt_price(r.typ_low)} – {fmt_price(r.typ_high)}'
            f' · extremo {fmt_price(r.est_low)} – {fmt_price(r.est_high)}</span></td>')


def pool_link() -> str:
    """URL del botón de GitHub que calcula el pool de un par (vacía si no se publica desde GitHub)."""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    return f"https://github.com/{repo}/actions/workflows/pool.yml" if repo else ""


def pool_button() -> str:
    """Enlace al botón de GitHub que calcula el pool de un par (solo al publicar desde GitHub)."""
    if not pool_link():
        return ""
    return (f'<p><a href="{html.escape(pool_link())}">'
            '🧮 Calcular el pool de un par (GitHub → Run workflow)</a></p>')


def write_index(assets: list[AssetResult], changes: list[dict], prev_date: str | None,
                warnings: list[str], out_dir: Path, now: pd.Timestamp,
                context: MarketContext | None = None, positions: list[dict] | None = None,
                watches: list[dict] | None = None) -> Path:
    """Página resumen de todos los activos de la lista, con los cambios desde la última ejecución."""
    rows = []
    for a in assets:
        name = html.escape(a.symbol) + (' <span class="kind">acción</span>' if a.kind == "accion" else "")
        link = f'<a href="etapas_{a.file_stem}.html">{name}</a>' if not a.error else name
        if a.error:
            rows.append(f'<tr><td class="sym">{link}</td><td colspan="5" class="err">'
                        f'{html.escape(a.error)}</td></tr>')
            continue
        state, sentence = alignment_state(a)
        color = next((c for k, c in _ALIGN_COLORS.items() if state.startswith(k)), "#666")
        cells = "".join(_stage_cell(a.timeframes[k]) for k in ORDER)
        token = ""
        if a.kind == "accion":
            t = a.token
            token = (f'<br><span class="muted">{html.escape(t["token"])}: {fmt_price(t["precio"])}'
                     f' ({t["diferencia"]:+.1%})</span>' if t and t.get("diferencia") is not None
                     else '<br><span class="muted">sin token Ondo</span>')
        rows.append(f'<tr><td class="sym">{link}<br><span class="muted">'
                    f'actual {fmt_price(a.last_price)}</span>{token}</td>{cells}'
                    f'<td><b style="color:{color}">{html.escape(state)}</b><br>'
                    f'<span class="small">{html.escape(sentence)}</span></td>{index_cell(a.liquidity)}</tr>')
    if changes:
        items = "".join(f"<li><b>{html.escape(c['simbolo'])}</b> {html.escape(c['marco'])}: "
                        f"{html.escape(c['texto'])}</li>" for c in changes)
        changes_html = f"<h2>Cambios desde {prev_date}</h2><ul>{items}</ul>"
    elif prev_date:
        changes_html = f"<h2>Cambios desde {prev_date}</h2><p class='muted'>Ninguno.</p>"
    else:
        changes_html = "<p class='muted'>Primera ejecución: los cambios aparecerán a partir de la próxima.</p>"
    warn_html = ("<h2>Avisos</h2><ul>" + "".join(f"<li>{html.escape(w)}</li>" for w in warnings)
                 + "</ul>") if warnings else ""
    legend = " ".join(f'<span class="chip" style="background:{c}">{s}</span> {STAGE_NAMES[s]}'
                      for s, c in STAGE_COLORS.items())
    page = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Etapas · resumen</title>
<style>
 body {{ font-family: system-ui, sans-serif; margin: 24px; color: #111; background: #fff; }}
 table {{ border-collapse: collapse; font-size: 14px; margin: 12px 0; }}
 th, td {{ border: 1px solid #ddd; padding: 8px 10px; text-align: left; vertical-align: top; }}
 th {{ background: #f4f4f5; }}
 .wrap {{ overflow-x: auto; }}
 .chip {{ display: inline-block; min-width: 18px; text-align: center; color: #fff; border-radius: 4px;
          font-weight: 600; padding: 0 5px; }}
 .trans {{ background: #ede9fe; color: #5b21b6; border-radius: 4px; padding: 0 4px; font-size: 12px; }}
 .muted {{ color: #666; font-size: 12px; }}
 .small {{ font-size: 12px; }}
 .sym {{ font-weight: 700; font-size: 15px; }}
 .kind {{ font-size: 11px; font-weight: 500; background: #e0f2fe; color: #075985; border-radius: 4px;
          padding: 0 4px; }}
 .err {{ color: #b91c1c; }}
 .disclaimer {{ color: #666; font-size: 13px; margin-top: 24px; }}
 details summary {{ cursor: pointer; margin: 14px 0 4px; }}
{LIQ_CSS}
{PANEL_CSS}
</style></head><body>
<h1>Etapas de Weinstein · resumen</h1>
<p><a href="guia.html">📘 Guía de lectura: qué significa cada dato y cómo interpretarlo</a></p>
{pool_button()}
<p class="muted">Actualizado {now:%Y-%m-%d %H:%M} UTC · solo velas cerradas · {legend}</p>
{_context_strip(context)}
{matrix_html(assets, changes)}
{changes_html}
{positions_html(positions or [])}
{watches_html(watches or [])}
<details><summary><b>Detalle por valor</b>: niveles, rangos, alineación y liquidez</summary>
<div class="wrap"><table>
<thead><tr><th>Activo</th><th>Mensual (contexto)</th><th>Semanal (tendencia)</th>
<th>Diario (entrada)</th><th>Alineación</th><th>Liquidez: paso 1 (etapa) y rango</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>
<p class="muted">{html.escape(RANGE_NOTE)}</p></details>
{warn_html}
<p class="disclaimer">{DISCLAIMER}</p>
</body></html>"""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "index.html"
    path.write_text(page, encoding="utf-8")
    return path


def _context_strip(ctx: MarketContext | None) -> str:
    """Franja breve del índice: sentimiento cripto y próxima reunión de la Fed."""
    if ctx is None:
        return ""
    bits = []
    if ctx.fng:
        past = "".join(f'<span title="{html.escape(c)}">({label}: {v})</span>'
                       for label, v, c in fng_history(ctx.fng))
        bits.append(f"Sentimiento cripto: <b>{ctx.fng['hoy']} · {html.escape(ctx.fng['clase'])}</b> {past}")
    nxt = next_fomc(ctx)
    if nxt:
        bits.append(f"Próxima reunión de la Fed: <b>{nxt[0]:%d/%m}–{nxt[1]:%d/%m}</b>")
    return f'<p class="small">{" · ".join(bits)} · titulares en cada informe</p>' if bits else ""
