"""Ajustes comunes: los tests nunca consultan fuentes de noticias ni pools reales."""
import pytest

from etapas import aave, horas_extremas, pools, rutina, simulador
from etapas.contexto import MarketContext


@pytest.fixture(autouse=True)
def _sin_red_de_noticias(monkeypatch):
    monkeypatch.setattr(rutina, "load_context", lambda now=None: MarketContext())


@pytest.fixture(autouse=True)
def _sin_red_de_pools(monkeypatch):
    def offline(*args, **kwargs):
        raise OSError("sin red en los tests")
    monkeypatch.setattr(pools, "_http_json", offline)
    monkeypatch.setattr(pools.time, "sleep", lambda s: None)      # sin esperas de reintento
    pools._window_cache.clear()
    pools._snap_cache.clear()
    aave._reserve_cache.clear()
    aave._provider_cache.clear()
    simulador._GAS_CACHE.clear()


@pytest.fixture(autouse=True)
def _sin_horas_extremas(monkeypatch, tmp_path):
    monkeypatch.setattr(horas_extremas, "CACHE", tmp_path / "horas_extremas.json")
