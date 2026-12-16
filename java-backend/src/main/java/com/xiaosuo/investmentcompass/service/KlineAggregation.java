package com.xiaosuo.investmentcompass.service;

import com.xiaosuo.investmentcompass.model.MarketData;
import com.xiaosuo.investmentcompass.model.StockKlineBar;

import java.time.DayOfWeek;
import java.time.LocalDate;
import java.time.temporal.TemporalAdjusters;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.stream.Collectors;

/** Pure conversion of chronological rows. No cache, mapper or Spring dependencies. */
final class KlineAggregation {
    private KlineAggregation() {}

    static int sourceLimit(String timeframe, int limit) {
        // Include enough daily rows for the oldest requested period, even in a partial week/month.
        int days = switch (timeframe) {
            case "1w" -> 7;
            case "1M" -> 31;
            default -> 1;
        };
        return (int) Math.min(Integer.MAX_VALUE, (long) days * limit);
    }

    static List<StockKlineBar> toBars(List<MarketData> rows, String timeframe, Integer limit) {
        if (!"1w".equals(timeframe) && !"1M".equals(timeframe)) {
            return rows.stream().map(KlineAggregation::single).toList();
        }
        var periods = rows.stream().collect(Collectors.groupingBy(
                row -> periodStart(row.getTradeDate(), timeframe), LinkedHashMap::new, Collectors.toList()));
        List<StockKlineBar> result = new ArrayList<>();
        Double previous = null;
        for (var group : periods.values()) {
            result.add(aggregate(group, previous));
            previous = group.getLast().getClose();
        }
        return limit == null ? result : new ArrayList<>(result.subList(Math.max(0, result.size() - limit), result.size()));
    }

    private static LocalDate periodStart(LocalDate day, String timeframe) {
        return "1w".equals(timeframe)
                ? day.with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY))
                : day.withDayOfMonth(1);
    }

    private static StockKlineBar single(MarketData row) {
        // Volume ratio and turnover require independent inputs. Leave unavailable fields null.
        return new StockKlineBar(row.getTradeDate(), row.getTsOpen(), row.getOpen(), row.getHigh(),
                row.getLow(), row.getClose(), row.getVolume(), row.getAmount(), row.getPctChg(),
                row.getClosed(), null, null);
    }

    private static StockKlineBar aggregate(List<MarketData> group, Double previous) {
        var first = group.getFirst();
        var last = group.getLast();
        double high = group.stream().mapToDouble(MarketData::getHigh).max().orElseThrow();
        double low = group.stream().mapToDouble(MarketData::getLow).min().orElseThrow();
        Long volume = group.stream().anyMatch(b -> b.getVolume() == null) ? null
                : group.stream().mapToLong(MarketData::getVolume).sum();
        Double amount = group.stream().anyMatch(b -> b.getAmount() == null) ? null
                : group.stream().mapToDouble(MarketData::getAmount).sum();
        Double pct = previous == null || previous <= 0 ? null : (last.getClose() / previous - 1) * 100;
        return new StockKlineBar(last.getTradeDate(), first.getTsOpen(), first.getOpen(), high,
                low, last.getClose(), volume, amount, pct, last.getClosed(), null, null);
    }
}
