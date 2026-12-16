package com.xiaosuo.investmentcompass.service;

import com.xiaosuo.investmentcompass.model.MarketData;
import org.junit.jupiter.api.Test;
import java.time.LocalDate;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class KlineAggregationTest {
    private MarketData row(String day, double price) {
        var data = new MarketData();
        data.setTradeDate(LocalDate.parse(day));
        data.setOpen(price);
        data.setHigh(price + 2);
        data.setLow(price - 1);
        data.setClose(price + 1);
        data.setVolume(50L);
        data.setAmount(500d);
        data.setClosed(1);
        return data;
    }

    private final List<MarketData> rows = List.of(
            row("2024-12-30", 10), row("2025-01-02", 12), row("2025-01-06", 11));

    @Test void groupsSameWeekAcrossYears() {
        var bars = KlineAggregation.toBars(rows, "1w", null);
        assertEquals(2, bars.size());
        var bar = bars.getFirst();
        assertEquals(10d, bar.getOpen());
        assertEquals(13d, bar.getClose());
        assertEquals(14d, bar.getHigh());
        assertEquals(9d, bar.getLow());
        assertEquals(100L, bar.getVolume());
        assertEquals(1000d, bar.getAmount());
    }

    @Test void rangeHasNoLimitAndMonthlyLimitUsesEnoughDays() {
        assertEquals(2, KlineAggregation.toBars(rows, "1M", null).size());
        var bars = KlineAggregation.toBars(rows, "1M", 1);
        assertEquals(1, bars.size());
        assertEquals(12d, bars.getFirst().getOpen());
        assertTrue(KlineAggregation.sourceLimit("1M", 12) >= 12 * 23);
        assertEquals(12, KlineAggregation.sourceLimit("1m", 12));
    }

    @Test void periodReturnUsesPreviousCloseAndPreservesMissingValues() {
        var bars = KlineAggregation.toBars(rows, "1w", null);
        assertNull(bars.getFirst().getPctChg());
        assertEquals((12d / 13d - 1) * 100, bars.getLast().getPctChg(), 1e-6);
        rows.getFirst().setAmount(null);
        rows.getFirst().setVolume(null);
        var first = KlineAggregation.toBars(rows, "1w", null).getFirst();
        assertNull(first.getAmount());
        assertNull(first.getVolume());
    }

    @Test void noSyntheticDailyMetrics() {
        var bar = KlineAggregation.toBars(rows, "1d", null).getFirst();
        assertNull(bar.getVolumeRatio());
        assertNull(bar.getTurnoverRate());
    }
}
