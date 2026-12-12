"""Rutina: analiza la lista de seguimiento, genera informes e índice y detecta cambios de etapa."""
import json
import os
import re
from pathlib import Path

import pandas as pd

from . import agentes, cribado, power4, vigilancia
from .analysis import AssetResult, analyze_symbol, parse_symbol
from .config import DISCLAIMER, ORDER, POOL_CHECK_CAPITAL, POOL_PROXY, TIMEFRAMES
from .contexto import MarketContext, headlines_for, load_context
from .guia import write_guide
from .liquidez import analyze_liquidity
from .posiciones import check as check_position, load_positions
from .report import fmt_price, write_html, write_index

_CRYPTO = re.compile(r"^[A-Z0-9]{1,15}$")
_STOCK = re.compile(r"^[A-Z0-9][A-Z0-9.^=-]{0,19}$")
_PAIR = re.compile(r"^[A-Z0-9]{1,15}/[A-Z0-9]{1,15}$")


def load_watchlist(path: Path) -> tuple[list[str], list[str]]:
    """Devuelve (símbolos, avisos). Ignora comentarios (#), líneas vacías y duplicados.

    Criptomonedas: BTC. Acciones: accion:NVDA (ticker de Yahoo Finance, p. ej. SAN.MC).
    Pares: par:ETH/BTC (precio de un criptoactivo en otro).
    """
    symbols, warnings = [], []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        raw = line.split("#", 1)[0].strip()
        if not raw:
            continue
        kind, ticker = parse_symbol(raw)
        sym = f"{kind}:{ticker}" if kind in ("accion", "par") else ticker
        if not {"accion": _STOCK, "par": _PAIR}.get(kind, _CRYPTO).match(ticker):
            warnings.append(f"{path.name} línea {n}: '{sym}' no parece un símbolo válido; se ignora")
        elif sym in symbols:
            warnings.append(f"{path.name} línea {n}: {sym} repetido; se ignora")
        else:
            symbols.append(sym)
    return symbols, warnings


def snapshot(assets: list[AssetResult]) -> dict:
    """Estado mínimo de cada activo para comparar entre ejecuciones."""
    out = {}
    for a in assets:
        out[a.key] = {
            k: {"etapa": r.stage, "transicion": r.transition, "vela": r.candle_time, "power4": r.power4,
                "power4_valida": r.power4_valid, "cierre": r.price, "confirma": r.confirm_level, "invalida": r.invalid_level}
            for k, r in a.timeframes.items() if r.status == "ok"
        }
    return out


def load_previous(hist_dir: Path, today: str) -> tuple[str, dict] | None:
    """Última instantánea anterior a hoy, si existe."""
    files = sorted(p for p in hist_dir.glob("*.json") if p.stem < today)
    if not files:
        return None
    data = json.loads(files[-1].read_text(encoding="utf-8"))
    return files[-1].stem, data["activos"]


def load_previous_positions(hist_dir: Path, today: str) -> dict:
    """Estado de las posiciones en la última instantánea anterior a hoy que las incluya."""
    for f in sorted((p for p in hist_dir.glob("*.json") if p.stem < today), reverse=True):
        data = json.loads(f.read_text(encoding="utf-8"))
        if "posiciones" in data:
            return data["posiciones"]
    return {}


def diff(prev: dict, curr: dict) -> list[dict]:
    """Cambios de etapa y transiciones nuevas entre dos instantáneas."""
    changes = []
    for sym, tfs in curr.items():
        if sym not in prev:
            changes.append({"simbolo": sym, "marco": "", "tipo": "lista", "texto": "añadido a la lista"})
            continue
        for k in ORDER:
            new, old = tfs.get(k), prev[sym].get(k)
            if not new or not old:
                continue
            label = TIMEFRAMES[k].label
            if new["etapa"] != old["etapa"]:
                changes.append({"simbolo": sym, "marco": label,
                                "texto": f"etapa {old['etapa']} → {new['etapa']}"})
            elif new["transicion"] and new["transicion"] != old["transicion"]:
                changes.append({"simbolo": sym, "marco": label,
                                "texto": f"entra en transición {new['transicion']}"})
            if old.get("power4") is not None and new.get("power4") not in (None, old["power4"]):
                changes.append({"simbolo": sym, "marco": label,
                                "texto": f"Power4 {old['power4']} → {new['power4']}"})
    for sym in prev:
        if sym not in curr:
            changes.append({"simbolo": sym, "marco": "", "tipo": "lista", "texto": "retirado de la lista"})
    return changes


def level_alerts(prev: dict, curr: dict) -> list[dict]:
    """Cierres que cruzan el nivel que confirma o que invalida de la ejecución anterior.

    Solo cuenta cuando hay una vela nueva cerrada en ese marco (así el semanal y el mensual no
    avisan cada día). La dirección depende de la etapa: en 1 y 2 confirmar es cerrar por encima
    e invalidar por debajo; en 3 y 4, al revés.
    """
    alerts = []
    for sym, tfs in curr.items():
        for k in ORDER:
            new, old = tfs.get(k), prev.get(sym, {}).get(k)
            if not new or not old or new["vela"] == old["vela"] or old.get("cierre") is None:
                continue
            close, up = new["cierre"], old["etapa"] in (1, 2)
            label = TIMEFRAMES[k].label
            for field, name in (("confirma", "que confirma"), ("invalida", "que invalida")):
                level = old.get(field)
                if level is None:
                    continue
                above = field == "confirma" if up else field == "invalida"
                if (close > level) if above else (close < level):
                    side = "por encima" if close > level else "por debajo"
                    alerts.append({"simbolo": sym, "marco": label, "tipo": "nivel",
                                   "texto": f"cierra {side} del nivel {name} de la etapa "
                                            f"{old['etapa']} ({fmt_price(level)} → cierre {fmt_price(close)})"})
    return alerts


def divergence_alerts(prev: dict, curr: dict) -> list[dict]:
    """Discrepancias nuevas entre Weinstein y Power4 (power4.divergence): avisa el día que aparece,
    no mientras dura."""
    alerts = []
    for sym, tfs in curr.items():
        for k in ORDER:
            new, old = tfs.get(k), prev.get(sym, {}).get(k)
            if not new or (d := power4.divergence(new["etapa"], new.get("power4"), new.get("cierre"),
                                                  new.get("invalida"), new.get("power4_valida"))) is None:
                continue
            if old and power4.divergence(old["etapa"], old.get("power4"),
                                         valid=old.get("power4_valida")) is not None:
                continue
            alerts.append({"simbolo": sym, "marco": TIMEFRAMES[k].label, "tipo": "discrepancia",
                           "texto": d[0].lower() + d[1:]})
    return alerts


def _lights(tfs: dict) -> dict:
    """Semáforos Power4 de una instantánea; las antiguas sin «power4_valida» no cuentan."""
    if any("power4_valida" not in v for v in tfs.values()):
        return {}
    return power4.lights({k: (v.get("power4"), v.get("power4_valida")) for k, v in tfs.items()})


def light_alerts(prev: dict, curr: dict) -> list[dict]:
    """Cambios de semáforo Power4 (largo plazo y swing) entre dos instantáneas."""
    alerts = []
    for sym, tfs in curr.items():
        old = _lights(prev.get(sym, {})) if sym in prev else {}
        for k, (light, why) in _lights(tfs).items():
            if k in old and old[k][0] != light:
                alerts.append({"simbolo": sym, "marco": "", "tipo": "semaforo",
                               "texto": f"semáforo Power4 {power4.PAIR_NAMES[k].lower()}: "
                                        f"{old[k][0]} → {light} ({why})"})
    return alerts


def write_alerts(items: list[dict], prev_date: str | None, out_dir: Path, today: str,
                 headlines: dict | None = None) -> Path | None:
    """Escribe out/alertas.md y out/alertas_titulo.txt si hay novedades (los usa GitHub Actions
    para abrir una issue, que GitHub envía por correo). Si no hay novedades, no escribe nada."""
    for name in ("alertas.md", "alertas_titulo.txt"):
        (out_dir / name).unlink(missing_ok=True)
    if not items:
        return None
    web = os.environ.get("ETAPAS_WEB_URL", "")
    n = f"{len(items)} novedad" + ("es" if len(items) != 1 else "")
    lines = [f"**{n}** en la rutina del {today}"
             + (f" (comparado con {prev_date})" if prev_date else "") + ":", ""]
    lines += [f"- **{c['simbolo']}**{' ' + c['marco'] if c['marco'] else ''}: {c['texto']}" for c in items]
    news = [(sym, hs) for sym, hs in (headlines or {}).items()
            if hs and any(c["simbolo"] == sym for c in items)]
    if news:
        lines += ["", "**Titulares recientes** (contexto, no señales):"]
        for sym, hs in news:
            lines += [f"- **{sym}**: " + " · ".join(f"[{h.title}]({h.link}) ({h.source}, {h.when:%d/%m})"
                                                    for h in hs[:3])]
    if web:
        lines += ["", f"Informes completos: {web}"]
    lines += ["", f"_{DISCLAIMER}_"]
    (out_dir / "alertas.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out_dir / "alertas_titulo.txt").write_text(
        f"Etapas {today}: {n}", encoding="utf-8")
    return out_dir / "alertas.md"


def add_liquidity(asset: AssetResult, log: list[str], reports: dict | None = None) -> None:
    """Calcula la liquidez concentrada de un criptoactivo y, si se pasa `reports` (caché por par),
    el neto real de cada ciclo con etapas.oportunidad. Una acción o ETF solo tiene pools a través del
    token que sigue su precio (POOL_PROXY: GLD → oro tokenizado). Un fallo nunca detiene la rutina."""
    if asset.error:
        return
    if asset.kind == "accion":
        if reports is not None and asset.symbol in POOL_PROXY:
            add_pool_report(asset, log, reports, POOL_PROXY[asset.symbol])
        return
    try:
        asset.liquidity = analyze_liquidity(asset)
    except Exception as e:  # la liquidez es un añadido: la etapa y el informe siguen igual
        log.append(f"{asset.key}: no se pudo calcular la liquidez ({type(e).__name__}: {str(e)[:120]})")
    if reports is not None:
        add_pool_report(asset, log, reports)
    if asset.liquidity is not None:
        for prof in asset.liquidity.profiles:
            for q in prof.quotes:
                if q.error and q.fee_day is None and "on-chain" in q.error:
                    log.append(f"{asset.key} {q.pool.label}: {q.error}")
                    break


def add_pool_report(asset: AssetResult, log: list[str], reports: dict, pair: str | None = None) -> None:
    """Rentabilidad real del par (comisiones cobradas, pérdida frente a mantener, gas, margen de
    seguridad y Aave), la misma que da /pool. BTC y par:BTC/USDC comparten el análisis. `pair`
    sustituye al del activo (acciones con POOL_PROXY)."""
    from .oportunidad import _analyze   # oportunidad importa medio paquete: solo cuando hace falta
    from .data import canonical_pair
    pair = pair or "/".join(canonical_pair(asset.base, asset.quote))
    if pair not in reports:
        rep = None
        try:
            rep = _analyze(pair, POOL_CHECK_CAPITAL, None)
            if rep.error:
                log.append(f"{asset.key}: rentabilidad del pool sin calcular ({rep.error[:120]})")
                rep = None
        except Exception as e:
            log.append(f"{asset.key}: rentabilidad del pool sin calcular ({type(e).__name__}: {str(e)[:120]})")
        reports[pair] = rep
    asset.pool_report = reports[pair]


def position_status(path: Path, assets: list[AssetResult], log: list[str]) -> list[dict]:
    """Estado de cada posición de posiciones.txt con el precio actual de su activo."""
    positions, warnings = load_positions(path)
    log.extend(warnings)
    # Activos frente al dólar (ETH) y pares (ETH/BTC, de «par:ETH/BTC» en la lista).
    prices = {a.symbol: a.last_price for a in assets if not a.error and a.kind in ("cripto", "par")}
    reports = {a.symbol: a.pool_report for a in assets
               if not a.error and a.kind in ("cripto", "par") and a.pool_report}
    by_symbol = {a.symbol: a for a in assets if not a.error and a.kind in ("cripto", "par")}
    out = []
    for pos in positions:
        if pos.symbol not in prices:
            log.append(f"posiciones.txt: {pos.symbol} no está en la lista de seguimiento; añádelo para vigilarlo")
        item = check_position(pos, prices.get(pos.symbol))
        rep = reports.get(pos.symbol)
        if rep is not None and item["estado"] != "sin precio":
            item["texto"] += today_hint(rep, item["estado"].startswith("fuera"))
        if pos.symbol in by_symbol and item["estado"] != "sin precio":
            exit_hint(item, pos.label, by_symbol[pos.symbol])
            p4_exit_hint(item, pos.label, by_symbol[pos.symbol])
        out.append(item)
    return out


def exit_hint(item: dict, label: str, asset: AssetResult) -> None:
    """Regla de cierre de Barrio Sésamo (sesamo.exit_signal) con la SMA20 del ciclo de la posición,
    que se lee de su nota (diario, semanal o mensual; si no lo dice, semanal)."""
    from . import sesamo as S
    cycle, given = S.parse_cycle(label)
    t = S.of_result(asset.timeframes.get(cycle), item["precio"])
    action, why = S.exit_signal(t, item["estado"].startswith("fuera"))
    item["salida"] = action
    item["texto"] += (f". Salida (media de 20, ciclo {S.CYCLE_NAMES[cycle]}"
                      + ("" if given else ", el que se usa si la nota no lo dice") + f"): {action}, {why}")
    if action == S.SALIR:
        item["aviso"] = True


def p4_exit_hint(item: dict, label: str, asset: AssetResult) -> None:
    """Salida de Power4 (power4.exit_signal): cerrar a USDC si el semanal del activo pasa a E3 o E4
    después de abrir y en esa vela el IL es peor que −5 %. La fecha de apertura (2026-12-10 o 10/12/2026)
    y el precio de entrada («entrada 2650»; si falta, el cierre semanal de la apertura) se leen de la nota.
    Solo para activos frente al dólar: entre dos volátiles (ETH/BTC) no está validada."""
    if getattr(asset, "kind", "cripto") != "cripto":
        return
    tf = asset.timeframes.get("1w")
    weekly = tf.candles if tf is not None and getattr(tf, "status", "") == "ok" else None
    action, why = power4.exit_signal(weekly, power4.parse_opened(label), item.get("min"), item.get("max"),
                                     power4.parse_entry(label))
    item["salida_p4"] = action
    item["texto"] += f". Salida (Power4, semanal): {action}, {why}"
    if action in (power4.SALIR, power4.REVISAR):
        item["aviso"] = True


def alert_state(i: dict) -> str:
    """Estado que se recuerda para avisar: el del rango y, si toca, las señales de salida."""
    return (i["estado"] + (" · salir (media de 20)" if i.get("salida") == "SALIR" else "")
            + {"SALIR": " · salir (Power4)", "REVISAR": " · revisar (Power4)"}.get(i.get("salida_p4"), ""))


def today_hint(rep, outside: bool) -> str:
    """Los dos pasos de /pool de hoy aplicados a una posición abierta: la misma lógica para seguir,
    reajustar o salir que para abrir."""
    from . import oportunidad as op
    state, o = op.overall(rep)
    go = state in (op.ABRIR, op.PRECAUCION)
    where = f" (ciclo {o.name.lower()}, {o.pool.label})" if o is not None and go else ""
    if outside:
        return (f". Hoy /pool: {state}{where}: " + ("reajusta al rango que propone" if go else
                "no reajustes; cierra o quédate con el token según tu stop-loss"))
    return f". Hoy /pool: {state}{where}" + ("" if go else ": si sale del rango, no reajustes")


def position_alerts(prev: dict, items: list[dict]) -> list[dict]:
    """Avisa cuando una posición cambia de estado (entra en zona de aviso, sale o vuelve)."""
    alerts = []
    for i in items:
        key = f"{i['simbolo']} {i['min']:g}-{i['max']:g}"
        old = prev.get(key)
        if alert_state(i) != old and (i["aviso"] or old is not None):
            alerts.append({"simbolo": i["simbolo"], "marco": "posición", "tipo": "posicion",
                           "texto": f"rango {i['min']:g}–{i['max']:g}: {i['texto']}"})
    return alerts


def load_previous_watches(hist_dir: Path, today: str) -> dict:
    """Estado de las vigilancias en la última instantánea anterior a hoy que las incluya."""
    for f in sorted((p for p in hist_dir.glob("*.json") if p.stem < today), reverse=True):
        data = json.loads(f.read_text(encoding="utf-8"))
        if "oportunidades" in data:
            return data["oportunidades"]
    return {}


def run(watchlist: Path, out_dir: Path, now: pd.Timestamp | None = None,
        positions_file: Path | None = None, ia: bool = False, watches_file: Path | None = None) -> int:
    now = now or pd.Timestamp.now(tz="UTC")
    today = now.strftime("%Y-%m-%d")
    log = []
    if not watchlist.exists():
        print(f"No existe la lista {watchlist}. Crea el archivo con un símbolo por línea.")
        return 1
    symbols, warnings = load_watchlist(watchlist)
    log.extend(warnings)
    if not symbols:
        print(f"La lista {watchlist} está vacía.")
        return 1

    context = load_context(now)
    assets, pool_reports = [], {}
    for sym in symbols:
        print(f"Analizando {sym}...", flush=True)
        asset = analyze_symbol(sym)
        assets.append(asset)
        if asset.error:
            log.append(f"{asset.key}: {asset.error}")
        else:
            add_liquidity(asset, log, pool_reports)
            write_html(asset, out_dir, index_link=True, context=context)

    hist_dir = out_dir / "historial"
    hist_dir.mkdir(parents=True, exist_ok=True)
    curr = snapshot([a for a in assets if not a.error])
    previous = load_previous(hist_dir, today)
    changes = diff(previous[1], curr) if previous else []
    changes += level_alerts(previous[1], curr) if previous else []
    changes += divergence_alerts(previous[1], curr) if previous else []
    changes += light_alerts(previous[1], curr) if previous else []
    if os.environ.get("ETAPAS_AVISO_PRUEBA"):
        changes.append({"simbolo": "PRUEBA", "marco": "", "tipo": "prueba",
                        "texto": "aviso de prueba: si te llega este correo, los avisos funcionan"})
    prev_date = previous[0] if previous else None

    positions = position_status(positions_file or watchlist.parent / "posiciones.txt", assets, log)
    # Solo la ejecución que envía el correo da por «avisados» los estados nuevos de posiciones y
    # vigilancias. En las demás (ETAPAS_AVISA=0: reejecuciones del mismo día) se conserva el último
    # estado avisado, para que la siguiente ejecución con correo todavía vea el cambio.
    notifies = os.environ.get("ETAPAS_AVISA", "1") != "0"
    prev_pos = load_previous_positions(hist_dir, today)
    changes += position_alerts(prev_pos, positions)
    pos_state = {f"{i['simbolo']} {i['min']:g}-{i['max']:g}": alert_state(i) for i in positions}
    if not notifies:
        pos_state = {k: prev_pos[k] for k in pos_state if k in prev_pos}

    # Vigilancia de oportunidades de liquidez (oportunidades.txt)
    watches, warnings = vigilancia.load_watches(watches_file or watchlist.parent / "oportunidades.txt")
    log.extend(warnings)
    watched = []
    for w in watches:
        print(f"Vigilando {w.key}...", flush=True)
        watched.append(vigilancia.check(w))
    prev_watch = load_previous_watches(hist_dir, today)
    changes += vigilancia.alerts(prev_watch, watched)
    # Cribado de duplas (opcional: solo si existe cribado.txt; deja out/cribado.md y cribado.json)
    crib = cribado.load_config(watchlist.parent / "cribado.txt")
    if crib:
        print("Cribado de duplas...", flush=True)
        screen = cribado.run(*crib)
        cribado.save(screen, out_dir)
        log.extend(f"cribado: {w}" for w in screen.warnings)
    watch_state = {i["clave"]: i["estado"] for i in watched if not i.get("error")}
    if not notifies:
        watch_state = {k: prev_watch[k] for k in watch_state if k in prev_watch}
    (hist_dir / f"{today}.json").write_text(
        json.dumps({"fecha": today, "activos": curr, "posiciones": pos_state, "oportunidades": watch_state},
                   ensure_ascii=False, indent=2),
        encoding="utf-8")

    # Agentes: dictamen por activo, listo para una IA (gratis: pegar en claude.ai; con --ia: API)
    for a in assets:
        if a.error:
            continue
        d = agentes.dictamen(a, a.liquidity, context, positions)
        agentes.write_prompt(d, out_dir)
        if ia:
            path, msg = agentes.ask_claude(d, out_dir)
            if path is None:
                log.append(f"{a.key}: IA no disponible: {msg}")

    write_guide(out_dir)
    index = write_index(assets, [c for c in changes if c.get("tipo") != "prueba"], prev_date, log,
                        out_dir, now, context, positions, watched)
    # Añadir o quitar valores de la lista se ve en la web, pero no genera correo
    headlines = {a.key: headlines_for(context, a.symbol, a.kind) for a in assets if not a.error}
    write_alerts([c for c in changes if c.get("tipo") != "lista"], prev_date, out_dir, today, headlines)

    ok = sum(1 for a in assets if not a.error)
    summary = (f"{now:%Y-%m-%d %H:%M} UTC · {ok}/{len(assets)} activos analizados · "
               f"{len(changes)} cambios" + (f" desde {prev_date}" if prev_date else " (primera ejecución)"))
    with open(out_dir / "rutina.log", "a", encoding="utf-8") as f:
        f.write(summary + "\n")
        for c in changes:
            f.write(f"    {c['simbolo']} {c['marco']}: {c['texto']}\n")
        for line in log:
            f.write(f"    AVISO {line}\n")
    print(summary)
    for c in changes:
        print(f"  · {c['simbolo']} {c['marco']}: {c['texto']}")
    for line in log:
        print(f"  ! {line}")
    print(f"Índice: {index}")
    return 0 if ok else 1
