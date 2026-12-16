package com.xiaosuo.investmentcompass.service;

import com.xiaosuo.investmentcompass.exception.BusinessException;
import org.junit.jupiter.api.BeforeEach;
import com.xiaosuo.investmentcompass.mapper.WatchlistMapper;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.transaction.annotation.Transactional;

import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest(properties = {
        "compass.quotes.enabled=false",
        "spring.datasource.url=jdbc:h2:mem:watch;MODE=MySQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1;NON_KEYWORDS=TYPE",
        "spring.datasource.driver-class-name=org.h2.Driver",
        "spring.datasource.username=sa", "spring.datasource.password="
})
@AutoConfigureMockMvc
@Transactional
class WatchlistIntegrationTest {
    @Autowired JdbcTemplate db;
    @Autowired WatchlistService service;
    @Autowired WatchlistMapper mapper;
    @Autowired MockMvc mvc;

    @BeforeEach void tables() {
        db.execute("CREATE TABLE IF NOT EXISTS stock_metadata(id INT AUTO_INCREMENT PRIMARY KEY, " +
                "symbol VARCHAR(20), stock_name VARCHAR(50), type VARCHAR(20), is_active INT)");
        db.execute("CREATE TABLE IF NOT EXISTS watchlist(id BIGINT AUTO_INCREMENT PRIMARY KEY, " +
                "symbol VARCHAR(20), symbol_name VARCHAR(50), group_name VARCHAR(50) NOT NULL, " +
                "sort_order INT, note VARCHAR(200), created_at DATETIME, updated_at DATETIME, UNIQUE(symbol, group_name))");
        db.execute("CREATE TABLE IF NOT EXISTS market_data(symbol VARCHAR(20), trade_date DATE, timeframe VARCHAR(5), " +
                "ts_open BIGINT, open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE, volume BIGINT, amount DOUBLE, " +
                "pct_chg DOUBLE, closed INT)");
        db.update("INSERT INTO stock_metadata(symbol, stock_name, type) VALUES ('000001.SZ','平安银行','STOCK')");
    }

    @Test void duplicateAndDefaultGroupAreIsolated() throws Exception {
        var first = service.add(" 000001.sz ", null);
        assertNotNull(first.getId());
        first.setNote("keep");
        first.setSortOrder(5);
        assertEquals(1, mapper.update(first));
        var same = service.add("000001", "  ");
        assertEquals(first.getId(), same.getId());
        assertEquals("keep", same.getNote());
        assertEquals(5, same.getSortOrder());
        mvc.perform(post("/watchlist/add").contentType("application/json")
                .content("{\"symbol\":\"000001\",\"groupName\":\" 研究 \"}"))
                .andExpect(jsonPath("$.code").value(0))
                .andExpect(jsonPath("$.data.symbolName").value("平安银行"))
                .andExpect(jsonPath("$.data.groupName").value("研究"));
        assertTrue(service.remove("000001", null));
        assertFalse(service.remove("000001.SZ", "默认"));
        var remaining = service.list();
        assertEquals(1, remaining.size());
        assertEquals("研究", remaining.getFirst().getGroupName());
        assertNull(remaining.getFirst().getClose());
        assertTrue(service.remove("000001", " 研究 "));
    }

    @Test void legacySymbolAndRealZeroChange() throws Exception {
        db.update("INSERT INTO watchlist(symbol,symbol_name,group_name) VALUES ('000001.SZ','平安银行','默认')");
        db.update("INSERT INTO market_data(symbol,timeframe,trade_date,close,pct_chg) VALUES ('000001','1d','2025-01-02',10,0)");
        service.add("000001", null);
        mvc.perform(get("/watchlist/list")).andExpect(jsonPath("$.data.length()").value(1))
                .andExpect(jsonPath("$.data[0].symbol").value("000001"))
                .andExpect(jsonPath("$.data[0].changePct").value(0))
                .andExpect(jsonPath("$.data[0].close").value(10));
        assertTrue(service.remove("000001", null));
    }

    @Test void invalidIdentifiersNeverWrite() {
        assertThrows(BusinessException.class, () -> service.add("000001.SH", null));
        assertThrows(BusinessException.class, () -> service.add("999999", null));
        assertThrows(BusinessException.class, () -> service.add("000001", "A".repeat(51)));
        assertThrows(BusinessException.class, () -> service.remove("1", "默认"));
        assertTrue(service.list().isEmpty());
    }
}
