CREATE TABLE IF NOT EXISTS stock_financial_version (
    id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    report_date DATE NOT NULL,
    source VARCHAR(40) NOT NULL,
    published_at DATETIME(6) NULL,
    publication_precision VARCHAR(12) NOT NULL,
    revised_at DATETIME(6) NULL,
    observed_at DATETIME(6) NOT NULL,
    available_at DATETIME(6) NOT NULL,
    availability_basis VARCHAR(30) NOT NULL,
    document_url VARCHAR(1024) NULL,
    digest CHAR(64) NOT NULL,
    payload JSON NOT NULL,
    UNIQUE KEY uk_report_version(symbol, report_date, source, digest),
    KEY idx_report_visible(symbol, report_date, available_at, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
