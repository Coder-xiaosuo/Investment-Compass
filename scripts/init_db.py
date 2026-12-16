"""Initialize an empty Investment Compass schema or apply additive migrations."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python-service"))


def main():
    from sqlalchemy import inspect
    from shared.database import engine

    if engine.dialect.name != "mysql" or engine.url.database != "investment_compass":
        raise RuntimeError("仅支持 investment_compass 的 MySQL 数据库")
    # Do not replay historical destructive or incompatible migrations.
    # The baseline contains literal percent signs in comments. No statement
    # takes bind parameters, so avoid DBAPI percent interpolation.
    bootstrap = engine.execution_options(isolation_level="AUTOCOMMIT", no_parameters=True)
    with bootstrap.connect() as db:
        if db.exec_driver_sql("SELECT DATABASE()").scalar_one() != "investment_compass":
            raise RuntimeError("数据库名不匹配")
        tables = set(inspect(db).get_table_names())
        baseline = (ROOT / "sql/schema.sql").read_text()
        required = set(re.findall(r"CREATE TABLE `(\w+)`", baseline))
        if tables and required - tables:
            raise RuntimeError(f"现有库不符合基线，缺少 {sorted(required - tables)}")
        if not tables:
            for stmt in re.split(r";\s*(?:\n|$)", re.sub(r"(?m)^--.*$", "", baseline)):
                if stmt.strip():
                    db.exec_driver_sql(stmt.strip())
        for path in sorted((ROOT / "sql").glob("V019__*.sql")):
            db.exec_driver_sql(path.read_text().strip())
        cols = {c["name"] for c in inspect(db).get_columns("stock_financial_version")}
        if not {"digest", "observed_at", "available_at", "published_at", "revised_at", "payload"} <= cols:
            raise RuntimeError("版本表结构与 V019 不一致")
        print("investment_compass ready", len(inspect(db).get_table_names()), "tables")


if __name__ == "__main__":
    main()
