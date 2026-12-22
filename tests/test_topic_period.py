"""El período de los modelos llega siempre al año en curso."""
from datetime import date
from pathlib import Path

from topic_modeling.config import load_config, resolve_end_year

ROOT = Path(__file__).resolve().parents[1]


def test_period_ends_in_the_current_year(monkeypatch):
    class NextYear(date):
        @classmethod
        def today(cls):
            return cls(2027, 1, 5)
    monkeypatch.setattr("topic_modeling.config.date", NextYear)
    assert load_config(ROOT / "config/topic_modeling.yml")["project"]["end_year"] == 2027
    assert resolve_end_year({"end_year": 2026})["end_year"] == 2026
    assert '"actual"' in (ROOT / "topic_modeling/stm_pipeline.R").read_text(encoding="utf-8")
