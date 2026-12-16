"""Vendor adapters supply normalized data. No database or model imports."""

from __future__ import annotations

import os
from datetime import date
from typing import Protocol


class FinancialProvider(Protocol):
    name: str

    def reports(self, code: str) -> list[dict]:
        """Amounts in CNY, percentages in percentage points, ratios dimensionless."""
        ...

    def valuations(self, code: str) -> list[dict]:
        """Dated market values in CNY and explicitly labelled multiples."""
        ...

    def daily(self, code: str, start: date, end: date, *, route: str | None = None) -> list:
        """Forward-adjusted closed daily KlineBars, shares and CNY, newest first."""
        ...


def get_provider(name: str | None = None) -> FinancialProvider:
    selected = (name or os.getenv("FINANCIAL_PROVIDER", "akshare")).lower().strip()
    if selected == "akshare":
        from providers.akshare_source import AkShareProvider

        return AkShareProvider()
    if selected == "tushare":
        from providers.tushare_source import TushareProvider
        from shared.runtime_settings import runtime_settings

        return TushareProvider(
            os.getenv("TUSHARE_TOKEN") or runtime_settings.get_plaintext("tushare.token")
        )
    raise ValueError(f"不支持的数据源 {selected}")
