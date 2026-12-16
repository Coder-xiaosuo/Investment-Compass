"""One immutable stock and information cutoff per research request."""

from dataclasses import dataclass
from datetime import date, datetime, time

from domain.market import as_date, stock_code
from services import (
    financial_data_service,
    industry_service,
    market_data_service,
    valuation_service,
)
from services.kline_reader import get_kline_bars


@dataclass(frozen=True)
class ResearchData:
    symbol: str
    as_of: date | str | None = None
    strict: bool = False

    def __post_init__(self):
        object.__setattr__(self, "symbol", stock_code(self.symbol))
        if self.as_of is not None:
            object.__setattr__(self, "as_of", as_date(self.as_of))

    def reports(self) -> dict:
        return financial_data_service.get_financial_report(
            self.symbol, as_of=self.as_of, strict=self.strict
        )

    def financials(self) -> dict:
        return financial_data_service.get_financial_abstract(
            self.symbol, as_of=self.as_of, strict=self.strict
        )

    def versions(self, period: date) -> dict:
        from providers.common import local_now
        from services import report_versions
        from shared.database import new_session

        cutoff = datetime.combine(self.as_of, time(15)) if self.as_of else local_now()
        with new_session() as db:
            items = report_versions.read(
                db, self.symbol, cutoff, report_date=period, all_versions=True, strict=self.strict
            )
        return {"symbol": self.symbol, "versions": items}

    def valuation(self) -> dict:
        return valuation_service.get_valuation(self.symbol, as_of=self.as_of)

    def industry(self, *, refresh: bool = True) -> dict:
        return industry_service.get_industry(
            self.symbol,
            auto_sync=refresh and self.as_of is None,
            as_of=self.as_of,
        )

    def history(self, count: int, timeframe: str = "1d", start: str | None = None) -> list[dict]:
        """Closed bars in chronological order, for API and replay."""
        return market_data_service.get_kline_history(
            self.symbol,
            timeframe,
            start,
            str(self.as_of) if self.as_of else None,
            count,
        )

    def technical_bars(self, count: int, timeframe: str = "1d"):
        """Indicator input is newest first and includes warm-up bars."""
        return get_kline_bars(
            self.symbol, timeframe, count, end_date=str(self.as_of) if self.as_of else None
        )
