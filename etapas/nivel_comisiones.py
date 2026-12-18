"""Nivel y escala de comisiones de los escenarios del simulador (ver GLOSSARY.md).

Los escenarios conservan la forma del histórico (semanas tranquilas y movidas), pero sus comisiones se
reescalan por un único factor, la **escala de comisiones** de un plazo:

    escala = nivel de comisiones × AJUSTE_COMISIONES × corrección por plazo

Este módulo es el único que la calcula. Quien construye escenarios pide `escala(h, plazo, politica)` y
multiplica por `Escala.factor`; nadie más combina sus partes. La **política de nivel** (`Politica`)
reúne todas las elecciones; la de por defecto (`POR_DEFECTO`) es la validada, y los estudios de `tools/`
pasan la suya en vez de cambiar el código.

Validación de cada constante (fuera de muestra, MetaProDB):
- NIVEL_DIAS: comisiones por unidad de liquidez de los últimos 90 días frente a la media del histórico.
  Validado (22-nov-2026, 23 pools, aperturas de dos años, factor calibrado con un año y aplicado al otro):
  sesgo 0,94–1,07 y 83–87 % de los pools dentro de ±20 %, frente a 0,86–1,05 y 52–70 % con un factor
  fijo de 0,85 sin nivel reciente. El factor por pool empeoraba.
- PICO_RATIO (8-dic-2026): si la última semana cobró más de 2 veces el nivel de 90 días, el de 90 días se
  queda corto. Medido (44 pools, ~3.400–3.800 aperturas semanales dic-2024 → nov-2026, real ÷ previsto
  relativo al sesgo de cada ventana): tras un pico, a 7 días: 90 d ×1,59 (corto), 30 d ×1,14, 7 d ×0,45
  (se pasa: anualizar la semana); a 30/60/90 días: 90 d ×1,31/1,14/1,13, media geométrica de 30 y 90 d
  ×1,12/0,95/0,94 (la más precisa). Sin pico, 90 d sigue siendo el de menor error.
  Regla: plazo ≤ 14 días → nivel de 30 días; 15–90 → √(nivel 30 × nivel 90); más de 90 → 90 días (no
  medido). Solo con la ventana por defecto: si se elige otra, se respeta.
- NIVEL_EWMA_VIDA / NIVEL_EWMA_PLAZO (12-dic-2026): hasta 30 días de plazo, la regla del pico se sustituye
  por la media móvil exponencial con vida media de 14 días. El salto en PICO_RATIO casi duplicaba la
  previsión de un día para otro (WBTC/WETH 0,3 %, 11→12-dic: 41,8 $ → 23,3 $ a 7 días con 5.000 $).
  Medido (tools/validar_pico_gradual.py: 54 pools, 45.991 aperturas diarias; tools/validar_pico_simulador.py:
  simulador completo, 12 pools, 1.260 aperturas por plazo, nov-2024 → dic-2026): error de comisiones a 7
  días 0,380 frente a 0,427 (tras un pico 0,367 frente a 0,457) y a 30 días 0,374 frente a 0,420 (0,286
  frente a 0,398), mejor los dos años; P10–P90 igual (81/80 %) y real ÷ simulado 1,00/0,99, sin recalibrar
  AJUSTE_COMISIONES. Salta la mitad de días que la regla del pico. A más de 30 días (no medido) sigue la
  regla del pico; el aviso de pico se mantiene como información.
- RECORTE_DIA / RECORTE_REF_DIAS / RECORTE_AJUSTE (14-dic-2026): antes de la media exponencial, cada día se
  recorta a 7 veces la mediana de los 30 días anteriores (solo pasado). Un pico de pocos días arrastraba la
  media semanas (cbBTC/WETH 0,3 % de Base, 172.000 $ en 3–5-dic frente a ~5.000 $ un día normal).
  Medido (tools/validar_pico_recorte.py: 54 pools, 46.053 aperturas diarias, 7 días): error 0,394 frente
  a 0,404; tras un pico 0,471 frente a 0,500 y real ÷ previsto 1,00 frente a 0,80. Con el simulador
  completo, error a 7/30 días: sin recorte 0,365/0,386, 5× 0,380/0,389, 7× 0,374/0,378, 10× 0,371/0,378.
  Se elige 7×. Recortar quita de media comisiones que sí vuelven (real ÷ simulado 1,09/1,12): RECORTE_AJUSTE
  lo devuelve solo en este tramo, sin tocar AJUSTE_COMISIONES, que vale para todos los plazos.
- AJUSTE_COMISIONES / EXPONENTE_PLAZO: factor común a 30 días y corrección por plazo, × (plazo/30)^−exponente.
  Con un factor constante (0,88) las comisiones salían bajas a 7 días (real ÷ simulado 1,12–1,16) y altas a
  90–180 días (0,64–0,79). Validado el 22-nov-2026 (17 pools, 6.273 aperturas, ajustando con un año y
  midiendo en el otro): exponente 0,15 y factor 0,82–0,86. El 23-nov-2026, con la volatilidad reciente de
  los escenarios (ver `simulador.escala_vol`), se recuadraron juntos: 0,97 y 0,05. Volver a la media del
  histórico empeoraba (las comisiones no rebotan) y prolongar su tendencia no aportaba.
  `simulador_aviso` vigila que AJUSTE_COMISIONES siga valiendo.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

if TYPE_CHECKING:                                    # solo para los tipos: simulador importa este módulo
    from .simulador import History

NIVEL_DIAS = 90
PICO_RATIO = 2.0
NIVEL_EWMA_VIDA = 14
NIVEL_EWMA_PLAZO = 30
RECORTE_DIA = 7.0
RECORTE_REF_DIAS = 30
RECORTE_AJUSTE = 1.08
AJUSTE_COMISIONES = 0.97
EXPONENTE_PLAZO = 0.05


@dataclass(frozen=True)
class Politica:
    """Cómo se mide el nivel de comisiones y se convierte en escala. `dias` None = sin nivel (factor 1);
    una ventana distinta de NIVEL_DIAS se respeta tal cual (sin media exponencial ni regla del pico).
    `recorte` None = sin recortar los días de pico."""
    dias: int | None = NIVEL_DIAS
    ajuste: float = AJUSTE_COMISIONES
    exponente: float = EXPONENTE_PLAZO
    ewma_vida: float = NIVEL_EWMA_VIDA
    ewma_plazo: float = NIVEL_EWMA_PLAZO
    recorte: float | None = RECORTE_DIA
    recorte_ref_dias: int = RECORTE_REF_DIAS
    recorte_ajuste: float = RECORTE_AJUSTE
    pico_ratio: float = PICO_RATIO

    def con(self, **cambios) -> "Politica":
        return replace(self, **cambios)


POR_DEFECTO = Politica()


@dataclass(frozen=True)
class Escala:
    """Escala de comisiones de un plazo y su desglose para mostrarlo. `factor` = nivel × ajuste × plazo;
    `pico` (última semana ÷ 90 días, si pasa de PICO_RATIO) es solo informativo."""
    factor: float
    nivel: float
    ventana: str
    pico: float | None
    ajuste: float
    plazo: float
    nota: str | None = None

    def campos(self) -> dict:
        """Los campos con que el resultado del simulador lo enseña (pantalla, consola, historial)."""
        return {"escala_comisiones": self.factor, "nivel_reciente": self.nivel, "nivel_ventana": self.ventana,
                "nivel_pico": self.pico, "nivel_nota": self.nota, "ajuste_comisiones": self.ajuste,
                "factor_plazo": self.plazo}


def escala(h: "History", plazo: float, politica: Politica = POR_DEFECTO) -> Escala:
    """Escala de comisiones de los escenarios a `plazo` días con esta historia y esta política."""
    nivel, ventana, pico = _nivel_efectivo(h, plazo, politica)
    fp = factor_plazo(plazo, politica.exponente)
    return Escala(politica.ajuste * nivel * fp, nivel, ventana, pico, politica.ajuste, fp,
                  _nota_pico(politica) if pico else None)


def nivel(h: "History", dias: int | None = NIVEL_DIAS) -> float:
    """Comisiones por unidad de liquidez de los últimos `dias` frente a la media del histórico."""
    y = h.q0 + h.q1
    if not dias or not len(y) or y.mean() <= 0:
        return 1.0
    hrs = h.df["hour"].iloc[:-1].to_numpy()
    recent = y[hrs > hrs[-1] - np.timedelta64(dias, "D")]
    return float(recent.mean() / y.mean()) if len(recent) else 1.0


def nivel_ewma(h: "History", vida: float = NIVEL_EWMA_VIDA, recorte: float | None = RECORTE_DIA,
               recorte_ref_dias: int = RECORTE_REF_DIAS) -> float:
    """Media móvil exponencial (vida media `vida` días) de las comisiones por unidad de liquidez, con los
    días de pico recortados (None = sin recorte), frente a la media del histórico."""
    y = np.nan_to_num(np.asarray(h.q0 + h.q1, float))
    if not len(y) or y.mean() <= 0:
        return 1.0
    yr = recortar_dias(y, recorte, recorte_ref_dias) if recorte else y
    a = 1 - 0.5 ** (1 / (vida * 24))
    return float(pd.Series(yr).ewm(alpha=a, adjust=True).mean().iloc[-1] / y.mean())


def recortar_dias(y: np.ndarray, k: float = RECORTE_DIA, dias_ref: int = RECORTE_REF_DIAS) -> np.ndarray:
    """Comisiones por hora con cada bloque de 24 h (contado desde la última hora) recortado a k veces la
    mediana de los `dias_ref` bloques anteriores (con al menos 7); las horas del día se escalan en proporción."""
    n = len(y) // 24
    if n < 8:
        return y
    off = len(y) - n * 24
    d = y[off:].reshape(n, 24).sum(axis=1)
    med = pd.Series(d).rolling(dias_ref, min_periods=7).median().shift(1).to_numpy()
    cap = np.where(np.isfinite(med) & (med > 0), k * med, np.inf)
    f = np.where(d > cap, cap / np.where(d > 0, d, 1.0), 1.0)
    out = y.copy()
    out[off:] = (y[off:].reshape(n, 24) * f[:, None]).ravel()
    return out


def factor_plazo(dias: float, exponente: float = EXPONENTE_PLAZO) -> float:
    """Corrección de las comisiones por plazo (1 a 30 días; validada entre 7 y 180)."""
    return (min(max(dias, 7), 365) / 30) ** -exponente


def _nota_pico(p: Politica) -> str:
    """Por qué, tras una semana de pico, no se usa ni el nivel de 90 días ni el de la última semana."""
    recorte = (f", con cada día recortado a {p.recorte:g} veces la mediana de los {p.recorte_ref_dias} días anteriores "
               "para que un pico de dos o tres días no la arrastre") if p.recorte else ""
    return ("Tras una semana de pico, el nivel de 90 días se queda corto (en el histórico, ×1,6 a 7 días); el de la "
            f"última semana, como el APR de MetaPro, se pasa (×0,45). Hasta {p.ewma_plazo:g} días se usa la media "
            f"exponencial de {p.ewma_vida:g} días, que es la que mejor acertó y no salta de un día para otro{recorte}.")


def _nivel_efectivo(h: "History", plazo: float, p: Politica) -> tuple[float, str, float | None]:
    """(nivel, ventana, pico): el de la ventana elegida o, con la de por defecto, la media exponencial hasta
    `ewma_plazo` días de plazo y, más allá, el de 90 días o el adaptativo tras un pico."""
    n = nivel(h, p.dias)
    if p.dias != NIVEL_DIAS or plazo > 90:
        return n, f"{p.dias or 0} d", None
    pico = nivel(h, 7) / n if n > 0 else 0.0
    if plazo <= p.ewma_plazo:
        return (nivel_ewma(h, p.ewma_vida, p.recorte, p.recorte_ref_dias) * p.recorte_ajuste,
                f"media exponencial {p.ewma_vida:g} d", pico if pico > p.pico_ratio else None)
    if pico <= p.pico_ratio:
        return n, f"{p.dias} d", None
    n30 = nivel(h, 30)
    if plazo <= 14:
        return n30, "30 d (tras un pico)", pico
    return math.sqrt(n30 * n), "entre 30 y 90 d (tras un pico)", pico
