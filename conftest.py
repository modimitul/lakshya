import os

# AgGrid (custom component) cannot render in AppTest; excel_table falls back to st.dataframe.
os.environ.setdefault("LAKSHYA_PLAIN_TABLES", "1")

import pytest


@pytest.fixture(autouse=True)
def _no_live_lifetime_high(monkeypatch):
    """The daily fetch looks up each stock's lifetime high on Yahoo; tests never touch the network."""
    import core.dma as dma

    monkeypatch.setattr(dma, "yf_ath_fetcher", lambda s: (float("nan"), None))
