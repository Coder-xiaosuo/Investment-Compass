"""Append-only financial facts. All stored datetimes are local Shanghai time."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import text

from domain.market import as_date
from providers.common import local_now

_META = {
    "raw_data",
    "name",
    "source",
    "id",
    "created_at",
    "updated_at",
    "document_url",
    "published_at",
    "revised_at",
    "observed_at",
    "availability_basis",
    "available_at",
}


def _timestamp(value):
    return datetime.fromisoformat(str(value)) if value else None


def snapshot(record, observed: datetime, previous=None):
    published = _timestamp(record.get("published_at"))
    revised = _timestamp(record.get("revised_at"))
    period = as_date(record["report_date"])
    if period > observed.date():
        raise ValueError("报告期在未来")
    if published and published.date() < period:
        raise ValueError("披露日期早于报告期")
    if (revised and revised > observed) or (published and published > observed):
        raise ValueError("披露或修订时间在未来")
    precise = bool(published and published.time() != time.min)
    available, basis = observed, "observed"
    # A notice date alone cannot prove the revision a vendor currently serves.
    dated = [v if v.time() != time.min else v + timedelta(days=1) for v in (published, revised) if v]
    if published and revised:
        available = max(dated)
        basis = "original_filing" if record.get("source") == "cninfo_original" else "vendor_revision"
    elif dated:
        available = max(observed, *dated)
    if previous is not None and (
        not revised or not previous["revised_at"] or revised <= _timestamp(previous["revised_at"])
    ):
        available, basis = max(observed, available), "observed_change"
    payload = {
        k: float(v) if isinstance(v, Decimal) else v
        for k, v in record.items()
        if k not in _META and v is not None
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str, allow_nan=False)
    source = record.get("source") or "legacy"
    fingerprint = hashlib.sha256(f"{encoded}|{published}|{revised}".encode()).hexdigest()
    return dict(
        symbol=record["symbol"],
        report_date=record["report_date"],
        source=source,
        published_at=published,
        publication_precision=("second" if precise else "day") if published else "unknown",
        revised_at=revised,
        observed_at=observed,
        available_at=available,
        availability_basis=basis,
        document_url=record.get("document_url"),
        digest=fingerprint,
        payload=encoded,
    )


def _version_digest(content_digest, predecessor):
    """Repeated polls are idempotent, but an A -> B -> A correction is a third version."""
    if not predecessor:
        return content_digest
    return hashlib.sha256(f"{predecessor}|{content_digest}".encode()).hexdigest()


def append(session, records, observed=None):
    if not records:
        return 0
    now = observed or local_now()
    symbol = records[0]["symbol"]
    old = session.execute(
        text("""
        SELECT report_date, source, revised_at, digest FROM stock_financial_version
        WHERE symbol=:symbol ORDER BY id FOR UPDATE
    """),
        {"symbol": symbol},
    ).mappings()
    previous = {}
    for r in old:
        key = (str(r["report_date"]), r["source"])
        prior = previous.get(key)
        previous[key] = (r, prior[0]["digest"] if prior else None)
    batch = []
    for record in records:
        if record["symbol"] != symbol:
            raise ValueError("财报批次包含其他证券")
        key = (str(record["report_date"]), record.get("source") or "legacy")
        last, predecessor = previous.get(key, (None, None))
        row = snapshot(record, now, last)
        if last and last["digest"] == _version_digest(row["digest"], predecessor):
            continue
        if last:
            row["digest"] = _version_digest(row["digest"], last["digest"])
        batch.append(row)
        previous[key] = (row, last["digest"] if last else None)
    if not batch:
        return 0
    columns = ", ".join(batch[0])
    params = ", ".join(":" + k for k in batch[0])
    result = session.execute(
        text(f"""
        INSERT INTO stock_financial_version ({columns}) VALUES ({params})
        ON DUPLICATE KEY UPDATE id=id
    """),
        batch,
    )
    return result.rowcount


def preserve_legacy(session, code):
    old = (
        session.execute(
            text("""
        SELECT * FROM stock_financial f WHERE f.symbol=:code AND NOT EXISTS (
          SELECT 1 FROM stock_financial_version v
          WHERE v.symbol=f.symbol AND v.report_date=f.report_date)
    """),
            {"code": code},
        )
        .mappings()
        .all()
    )
    for row in old:
        append(
            session,
            [dict(row, source="legacy_" + row["source"])],
            max(row["created_at"], row["updated_at"]),
        )
    return len(old)


def read(session, code, cutoff, *, report_date=None, all_versions=False, strict=False):
    query = """SELECT * FROM stock_financial_version WHERE symbol=:code AND available_at <= :cutoff"""
    params = {"code": code, "cutoff": cutoff}
    if strict:
        query += " AND observed_at <= :cutoff"
    if report_date:
        query += " AND report_date=:period"
        params["period"] = report_date
    query += " ORDER BY report_date DESC, available_at DESC, id DESC"
    rows = session.execute(text(query), params).mappings()
    seen, result = set(), []
    for row in rows:
        key = row["report_date"]
        if not all_versions and key in seen:
            continue
        seen.add(key)
        item = json.loads(row["payload"])
        item.update(
            {
                k: str(row[k]) if isinstance(row[k], (date, datetime)) else row[k]
                for k in (
                    "source",
                    "available_at",
                    "observed_at",
                    "published_at",
                    "publication_precision",
                    "revised_at",
                    "document_url",
                    "availability_basis",
                    "digest",
                )
            }
        )
        result.append(item)
        if not all_versions and len(result) == 4:
            break
    return result
