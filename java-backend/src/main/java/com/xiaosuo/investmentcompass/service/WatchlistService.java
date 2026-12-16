package com.xiaosuo.investmentcompass.service;

import com.mybatisflex.core.query.QueryWrapper;
import com.xiaosuo.investmentcompass.exception.BusinessException;
import com.xiaosuo.investmentcompass.exception.ErrorCode;
import com.xiaosuo.investmentcompass.mapper.MarketDataMapper;
import com.xiaosuo.investmentcompass.mapper.StockMetadataMapper;
import com.xiaosuo.investmentcompass.mapper.WatchlistMapper;
import com.xiaosuo.investmentcompass.model.MarketData;
import com.xiaosuo.investmentcompass.model.StockMetadata;
import com.xiaosuo.investmentcompass.model.Watchlist;
import lombok.RequiredArgsConstructor;
import lombok.Data;
import org.springframework.stereotype.Service;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Locale;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.transaction.annotation.Transactional;
import java.util.stream.Collectors;

/**
 * 自选股管理服务
 * <p>
 * 提供自选股的列表查询、添加、删除和排序功能。
 * 列表返回时联动股票名称与最新行情（收盘价、涨跌幅、前收盘价）。
 */
@Service
@RequiredArgsConstructor
public class WatchlistService {

    private final WatchlistMapper watchlistMapper;

    private final StockMetadataMapper stockMetadataMapper;

    private final MarketDataMapper marketDataMapper;

    /**
     * 获取所有自选股列表（含股票名称与最新行情）
     * <p>
     * 按排序字段升序返回所有自选股记录，并批量关联最新日线行情。
     *
     * @return 自选股列表（含名称与行情）
     */
    public List<WatchlistQuote> list() {
        QueryWrapper queryWrapper = QueryWrapper.create()
                .orderBy(Watchlist::getSortOrder, true).orderBy(Watchlist::getId, true);
        List<Watchlist> watchlists = watchlistMapper.selectListByQuery(queryWrapper);
        if (watchlists.isEmpty()) {
            return Collections.emptyList();
        }

        List<String> symbols = watchlists.stream()
                .flatMap(w -> aliases(w.getSymbol()).stream()).distinct().toList();
        List<MarketData> quotes = marketDataMapper.selectLatestQuote(symbols);
        Map<String, MarketData> quoteMap = quotes.stream()
                .collect(Collectors.toMap(
                        MarketData::getSymbol,
                        q -> q,
                        (a, b) -> a,
                        LinkedHashMap::new));

        return watchlists.stream()
                .map(w -> {
                    WatchlistQuote quote = new WatchlistQuote();
                    quote.setId(w.getId());
                    quote.setSymbol(aliases(w.getSymbol()).getFirst());
                    quote.setSymbolName(w.getSymbolName());
                    quote.setGroupName(w.getGroupName());
                    quote.setSortOrder(w.getSortOrder());
                    quote.setNote(w.getNote());
                    quote.setCreatedAt(w.getCreatedAt());
                    quote.setUpdatedAt(w.getUpdatedAt());

                    MarketData md = aliases(w.getSymbol()).stream().map(quoteMap::get)
                            .filter(java.util.Objects::nonNull)
                            .max(java.util.Comparator.comparing(MarketData::getTradeDate)).orElse(null);
                    if (md != null) {
                        quote.setClose(md.getClose());
                        quote.setChangePct(md.getPctChg());
                        quote.setTradeDate(md.getTradeDate());
                        Double close = md.getClose();
                        Double pct = md.getPctChg();
                        if (close != null && pct != null && pct > -100) {
                            quote.setPreClose(close / (1 + pct / 100));
                        }
                    }
                    return quote;
                })
                .collect(Collectors.toList());
    }

    // 兼容旧库的交易所后缀。新增记录统一用六位代码，保留前导零。
    private static List<String> aliases(String symbol) {
        String value = symbol == null ? "" : symbol.strip().toUpperCase(Locale.ROOT);
        if (!value.matches("[0-9]{6}(\\.(SH|SZ|BJ))?")) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR, "股票代码须为六位数字，可带交易所后缀");
        }
        String code = value.substring(0, 6);
        String suffix = switch (code.charAt(0)) {
            case '4', '8', '9' -> ".BJ";
            case '5', '6' -> ".SH";
            default -> ".SZ";
        };
        if (value.length() > 6 && !value.equals(code + suffix)) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR, "股票代码与交易所不匹配");
        }
        return List.of(code, code + suffix);
    }

    private static String group(String value) {
        String name = value == null || value.isBlank() ? "默认" : value.strip();
        if (name.codePointCount(0, name.length()) > 50) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR, "分组名称最多 50 个字符");
        }
        return name;
    }

    private static QueryWrapper membership(List<String> symbols, String name) {
        return QueryWrapper.create().in(Watchlist::getSymbol, symbols)
                .eq(Watchlist::getGroupName, name);
    }

    public Watchlist add(String symbol, String groupName) {
        List<String> symbols = aliases(symbol);
        String name = group(groupName);
        Watchlist existing = watchlistMapper.selectOneByQuery(membership(symbols, name).limit(1));
        if (existing != null) return existing;

        StockMetadata metadata = stockMetadataMapper.selectOneByQuery(QueryWrapper.create()
                .in(StockMetadata::getSymbol, symbols).eq("type", "STOCK").limit(1));
        if (metadata == null) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR, "股票未登记，请核对代码或先同步股票基础信息");
        }
        Watchlist item = new Watchlist();
        item.setSymbol(symbols.getFirst());
        item.setSymbolName(metadata.getStockName());
        item.setGroupName(name);
        item.setSortOrder(0);
        try {
            watchlistMapper.insert(item);
            return item;
        } catch (DuplicateKeyException ex) {
            // 两个客户端并发添加时以唯一索引为准，保留原排序和备注。
            Watchlist winner = watchlistMapper.selectOneByQuery(membership(symbols, name).limit(1));
            if (winner == null) throw ex;
            return winner;
        }
    }

    public boolean remove(String symbol, String groupName) {
        return watchlistMapper.deleteByQuery(membership(aliases(symbol), group(groupName))) > 0;
    }

    /**
     * 重新排序自选股
     * <p>
     * 批量更新自选股的排序值。
     *
     * @param items 排序项列表，包含自选股ID和新的排序值
     */
    @Transactional
    public void reorder(List<ReorderItem> items) {
        if (items == null || items.stream().anyMatch(i -> i == null || i.id == null
                || i.sortOrder == null || i.sortOrder < 0)) {
            throw new BusinessException(ErrorCode.PARAMS_ERROR, "无效的排序项");
        }
        for (ReorderItem item : items) {
            Watchlist watchlist = watchlistMapper.selectOneById(item.getId());
            if (watchlist != null) {
                watchlist.setSortOrder(item.getSortOrder());
                watchlistMapper.update(watchlist);
            }
        }
    }

    /**
     * 排序项
     */
    @Data
    public static class ReorderItem {
        private Long id;
        private Integer sortOrder;
    }

    /**
     * 自选股列表项（含股票名称与最新行情）
     */
    @Data
    public static class WatchlistQuote {
        private Long id;
        /** 股票代码 */
        private String symbol;
        /** 股票名称 */
        private String symbolName;
        /** 分组名称 */
        private String groupName;
        /** 排序值 */
        private Integer sortOrder;
        /** 备注 */
        private String note;
        /** 创建时间 */
        private java.util.Date createdAt;
        /** 更新时间 */
        private java.util.Date updatedAt;
        /** 最新收盘价 */
        private Double close;
        /** 涨跌幅（%） */
        private Double changePct;
        /** 前收盘价 */
        private Double preClose;
        /** 最新交易日 */
        private java.time.LocalDate tradeDate;
    }
}
