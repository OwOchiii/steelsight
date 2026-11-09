import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from steelsight.core import config
from steelsight.core import db  # noqa: E402


@pytest.fixture
def engine(tmp_path):
    """SQLite riêng cho mỗi test (không đụng data/violations.db)."""
    eng = db.make_engine(str(tmp_path / "test.db"))
    yield eng
    eng.dispose()


@pytest.fixture
def cfg(monkeypatch):
    """Đặt tạm hằng số config trong 1 test: cfg(GATE_IDENTIFY_SECONDS=2)."""
    def set_(**kw):
        for k, v in kw.items():
            assert hasattr(config, k), k
            monkeypatch.setattr(config, k, v)
    return set_
