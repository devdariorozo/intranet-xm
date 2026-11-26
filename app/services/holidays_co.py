"""Festivos de Colombia para el calendario. Usa la librería `holidays` y cae
a un conjunto mínimo si no está disponible."""
from datetime import date
from functools import lru_cache
from typing import Dict


@lru_cache(maxsize=8)
def holidays_for_year(year: int) -> Dict[str, str]:
    """Devuelve {'YYYY-MM-DD': 'nombre'} de los festivos del año."""
    try:
        import holidays  # type: ignore
        co = holidays.Colombia(years=year)
        return {d.isoformat(): name for d, name in co.items()}
    except Exception:
        # Fallback: festivos fijos principales (sin los movibles de Emiliani)
        fixed = {
            (1, 1): "Año Nuevo",
            (5, 1): "Día del Trabajo",
            (7, 20): "Independencia",
            (8, 7): "Batalla de Boyacá",
            (12, 8): "Inmaculada Concepción",
            (12, 25): "Navidad",
        }
        return {date(year, m, d).isoformat(): name for (m, d), name in fixed.items()}


def is_holiday(day: date) -> bool:
    return day.isoformat() in holidays_for_year(day.year)


def holiday_name(day: date) -> str:
    return holidays_for_year(day.year).get(day.isoformat(), "")
