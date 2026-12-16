package com.xiaosuo.investmentcompass.service;

import com.mybatisflex.core.query.QueryWrapper;
import com.xiaosuo.investmentcompass.cache.KlineCacheService;
import com.xiaosuo.investmentcompass.cache.StockMetadataCache;
import com.xiaosuo.investmentcompass.exception.ErrorCode;
import com.xiaosuo.investmentcompass.exception.ThrowUtils;
import com.xiaosuo.investmentcompass.mapper.MarketDataMapper;
import com.xiaosuo.investmentcompass.model.*;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.util.Collections;
import java.util.List;

/** Resolve symbols and cache only unbounded-by-date market queries. */
@Service
@RequiredArgsConstructor
public class KlineService {
    private final MarketDataMapper marketDataMapper;
    private final StockMetadataCache stockMetadataCache;
    private final KlineCacheService klineCacheService;

    /**
     * 补全股票代码后缀
     * <p>
     * 若 symbol 不含交易所后缀，则从本地缓存的品种快照中按前缀查找补全。
     */
    private String resolveSymbol(String symbol) {
        if (symbol.contains(".")) {
            return symbol;
        }
        String resolved = stockMetadataCache.findSymbolByPrefix(symbol);
        return resolved != null ? resolved : symbol;
    }

    /**
     * 获取K线历史数据（支持日期范围）
     * <p>
     * 查询指定股票在指定周期下的K线数据，按日期升序返回。
     * 日期范围优先于 limit；若同时提供 start_date/end_date 则忽略 limit。
     * 支持不带交易所后缀的股票代码（自动补全）。
     *
     * @param symbol    股票代码，可带或不带交易所后缀
     * @param timeframe K线周期（1m/5m/15m/30m/1h/4h/1d）
     * @param startDate 开始日期（可选），与 endDate 同时提供时忽略 limit
     * @param endDate   结束日期（可选），与 startDate 同时提供时忽略 limit
     * @param limit     返回的K线数量上限，默认120
     * @return K线响应数据，包含股票代码、周期和K线列表
     */
    public StockKlineResponse getKlineHistory(String symbol, String timeframe,
                                               LocalDate startDate, LocalDate endDate, Integer limit) {
        ThrowUtils.throwIf(symbol == null || symbol.isBlank(), ErrorCode.PARAMS_ERROR, "股票代码不能为空");
        ThrowUtils.throwIf(timeframe == null || timeframe.isBlank(), ErrorCode.PARAMS_ERROR, "时间周期不能为空");

        symbol = resolveSymbol(symbol);

        if (limit == null || limit <= 0) {
            limit = 120;
        }

        final String resolved = symbol;
        final int barsLimit = limit;

        List<StockKlineBar> bars;
        if (startDate != null || endDate != null) {
            // 日期区间组合近乎无限、命中率极低，直接穿透
            bars = loadBars(resolved, timeframe, startDate, endDate, barsLimit);
        } else {
            // limit 模式是热点路径，走 Cache-Aside（Redis，Python 写库后版本号递增失效）
            bars = klineCacheService.getOrLoad(resolved, timeframe, barsLimit,
                    () -> loadBars(resolved, timeframe, null, null, barsLimit));
        }

        return new StockKlineResponse(resolved, timeframe, bars);
    }

    /**
     * 从数据库加载 K 线（含周线/月线聚合）
     *
     * @param symbol    股票代码，含交易所后缀
     * @param timeframe K 线周期
     * @param startDate 开始日期，与 endDate 同时为空时按 limit 截取
     * @param endDate   结束日期
     * @param limit     返回的 K 线数量上限
     * @return 按日期升序的 K 线列表
     */
    private List<StockKlineBar> loadBars(String symbol, String timeframe,
                                          LocalDate startDate, LocalDate endDate, int limit) {
        // 判断是否走聚合（周线/月线从日线聚合）
        boolean isAggregated = "1w".equals(timeframe) || "1M".equals(timeframe);
        String queryTimeframe = isAggregated ? "1d" : timeframe;

        QueryWrapper queryWrapper = QueryWrapper.create()
                .where("symbol = ?", symbol)
                .and("timeframe = ?", queryTimeframe);

        boolean hasDateRange = startDate != null && endDate != null;
        if (startDate != null) queryWrapper.and("trade_date >= ?", startDate);
        if (endDate != null) queryWrapper.and("trade_date <= ?", endDate);

        queryWrapper.orderBy("trade_date", false).orderBy("ts_open", false);

        if (!hasDateRange) {
            queryWrapper.limit(KlineAggregation.sourceLimit(timeframe, limit));
        }

        List<MarketData> list = marketDataMapper.selectListByQuery(queryWrapper);
        Collections.reverse(list); // 转为升序（聚合需要升序数据）

        return KlineAggregation.toBars(list, timeframe, hasDateRange ? null : limit);
    }

    /**
     * 获取K线历史数据（仅 limit 模式，向后兼容）
     */
    public StockKlineResponse getKlineHistory(String symbol, String timeframe, Integer limit) {
        return getKlineHistory(symbol, timeframe, null, null, limit);
    }

}
