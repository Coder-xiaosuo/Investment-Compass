package com.xiaosuo.investmentcompass.service;

import com.mybatisflex.core.query.QueryWrapper;
import com.xiaosuo.investmentcompass.cache.StockMetadataCache;
import com.xiaosuo.investmentcompass.exception.ErrorCode;
import com.xiaosuo.investmentcompass.exception.ThrowUtils;
import com.xiaosuo.investmentcompass.mapper.MarketDataMapper;
import com.xiaosuo.investmentcompass.mapper.MonitorMapper;
import com.xiaosuo.investmentcompass.mapper.StockMetadataMapper;
import com.xiaosuo.investmentcompass.model.*;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.stream.Collectors;

/**
 * 股票数据服务
 * <p>
 * 提供股票搜索、实时行情查询、K线历史数据查询等核心数据服务。
 */
@Service
@RequiredArgsConstructor
public class StockService {

    private final StockMetadataMapper stockMetadataMapper;

    private final MarketDataMapper marketDataMapper;

    private final MonitorMapper monitorMapper;

    private final IndicatorService indicatorService;

    private final StockMetadataCache stockMetadataCache;

    private final KlineService klines;

    /**
     * 搜索股票
     * <p>
     * 基于本地缓存的整表快照做内存匹配（等价于原 symbol/stock_name 的左模糊 LIKE），
     * 避免每次请求回库全表扫描。
     *
     * @param keyword 搜索关键词
     * @param limit   返回结果数量上限
     * @return 搜索结果列表
     */
    public List<StockSearchItem> searchStocks(String keyword, Integer limit) {
        ThrowUtils.throwIf(keyword == null || keyword.isBlank(), ErrorCode.PARAMS_ERROR, "关键词不能为空");

        if (limit == null || limit <= 0) {
            limit = 10;
        }

        String lowerKeyword = keyword.toLowerCase(Locale.ROOT);

        return stockMetadataCache.getAll().stream()
                .filter(item -> containsIgnoreCase(item.getSymbol(), lowerKeyword)
                        || containsIgnoreCase(item.getStockName(), lowerKeyword))
                .limit(limit)
                .map(item -> new StockSearchItem(
                        item.getSymbol(),
                        item.getStockName()))
                .collect(Collectors.toList());
    }

    /**
     * 大小写不敏感的子串匹配（对齐 utf8mb4_0900_ai_ci 的 LIKE 行为）
     */
    private static boolean containsIgnoreCase(String value, String lowerKeyword) {
        return value != null && value.toLowerCase(Locale.ROOT).contains(lowerKeyword);
    }

    /**
     * 获取指定股票的最新行情
     * <p>
     * 查询每个股票最新的日K线数据，并计算前收盘价。
     *
     * @param symbols 股票代码列表
     * @return 最新行情列表，包含收盘价、涨跌幅、前收盘价
     */
    public List<StockQuote> getLatestQuote(List<String> symbols) {
        ThrowUtils.throwIf(symbols == null || symbols.isEmpty(), ErrorCode.PARAMS_ERROR, "股票代码不能为空");

        List<MarketData> list = marketDataMapper.selectLatestQuote(symbols);

        return list.stream()
                .map(item -> {
                    Double pct = item.getPctChg();
                    Double close = item.getClose();
                    Double preClose = (pct != null && pct > -100 && close != null)
                            ? close / (1 + pct / 100)
                            : null;
                    return new StockQuote(
                            item.getSymbol(),
                            item.getTradeDate(),
                            close,
                            pct,
                            preClose);
                })
                .collect(Collectors.toList());
    }

    /**
     * 获取个股详情
     * <p>
     * 聚合 stock_metadata 与 market_data 最新 1d 记录，返回个股详情。
     *
     * @param symbol 股票代码，含交易所后缀
     * @return 个股详情
     */
    public StockDetail getStockDetail(String symbol) {
        ThrowUtils.throwIf(symbol == null || symbol.isBlank(), ErrorCode.PARAMS_ERROR, "股票代码不能为空");

        QueryWrapper qw = QueryWrapper.create().where("symbol = ?", symbol);
        StockMetadata metadata = stockMetadataMapper.selectOneByQuery(qw);
        ThrowUtils.throwIf(metadata == null, ErrorCode.NOT_FOUND_ERROR, "股票不存在");

        MarketData latest = monitorMapper.selectStockLatestBySymbol(symbol);

        QueryWrapper qw2 = QueryWrapper.create()
                .where("symbol = ?", symbol)
                .and("timeframe = ?", "1d")
                .orderBy("trade_date", false)
                .limit(2);
        List<MarketData> lastTwo = marketDataMapper.selectListByQuery(qw2);

        Double change = null;
        Double changePercent = null;
        if (lastTwo != null && lastTwo.size() == 2) {
            Double latestClose = lastTwo.get(0).getClose();
            Double preClose = lastTwo.get(1).getClose();
            if (latestClose != null && preClose != null) {
                change = latestClose - preClose;
                if (preClose != 0) {
                    changePercent = (change / preClose) * 100;
                }
            }
        }

        StockDetail detail = new StockDetail();
        detail.setSymbol(metadata.getSymbol());
        detail.setStockName(metadata.getStockName());
        detail.setIndustry(null);
        detail.setListDate(null);

        if (latest != null) {
            detail.setLatestClose(latest.getClose());
            detail.setLatestOpen(latest.getOpen());
            detail.setLatestHigh(latest.getHigh());
            detail.setLatestLow(latest.getLow());
            detail.setLatestVolume(latest.getVolume());
            detail.setLatestAmount(latest.getAmount());
            detail.setLatestPctChg(latest.getPctChg());
            detail.setLatestTradeDate(latest.getTradeDate());
        }

        detail.setChange(change);
        detail.setChangePercent(changePercent);

        return detail;
    }

    /**
     * 获取技术指标
     * <p>
     * 根据 K 线数据计算指定类型的技术指标。
     *
     * @param symbol 股票代码，含交易所后缀
     * @param type   指标类型：ma / ema / macd
     * @param period 指标周期（ma/ema 时使用，为空则使用默认值）
     * @param limit  返回的 K 线数量上限
     * @return 技术指标计算结果
     */
    public IndicatorResult getIndicators(String symbol, String type, Integer period, Integer limit) {
        ThrowUtils.throwIf(symbol == null || symbol.isBlank(), ErrorCode.PARAMS_ERROR, "股票代码不能为空");
        ThrowUtils.throwIf(type == null || type.isBlank(), ErrorCode.PARAMS_ERROR, "指标类型不能为空");

        StockKlineResponse klineResponse = klines.getKlineHistory(symbol, "1d", limit);
        List<StockKlineBar> bars = klineResponse.getBars();

        int size = bars.size();
        double[] closes = new double[size];
        List<LocalDate> tradeDates = new ArrayList<>(size);
        for (int i = 0; i < size; i++) {
            StockKlineBar bar = bars.get(i);
            Double close = bar.getClose();
            closes[i] = close != null ? close : Double.NaN;
            tradeDates.add(bar.getTradeDate());
        }

        IndicatorResult result = new IndicatorResult();
        result.setSymbol(symbol);
        result.setType(type);
        result.setTradeDates(tradeDates);

        if ("ma".equals(type)) {
            if (period == null) {
                period = 20;
            }
            double[] values = indicatorService.ma(closes, period);
            result.setValues(convertToList(values));
        } else if ("ema".equals(type)) {
            if (period == null) {
                period = 12;
            }
            double[] values = indicatorService.ema(closes, period);
            result.setValues(convertToList(values));
        } else if ("macd".equals(type)) {
            Map<String, double[]> macdMap = indicatorService.macd(closes);
            result.setDif(convertToList(macdMap.get("dif")));
            result.setDea(convertToList(macdMap.get("dea")));
            result.setMacd(convertToList(macdMap.get("macd")));
        } else {
            ThrowUtils.throwIf(true, ErrorCode.PARAMS_ERROR, "不支持的指标类型: " + type);
        }

        return result;
    }

    private List<Double> convertToList(double[] arr) {
        List<Double> list = new ArrayList<>(arr.length);
        for (double v : arr) {
            if (Double.isNaN(v)) {
                list.add(null);
            } else {
                list.add(v);
            }
        }
        return list;
    }
}
