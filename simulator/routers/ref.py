# Reference data endpoints
import random
from datetime import date, timedelta

from fastapi import APIRouter, HTTPException

from data import ref_data as d
from db import pool

router = APIRouter(prefix="/ref", tags=["ref"])

# Seed order matters (foreign keys)
TABLES = [
    "currency", "country", "province", "city", "fx_rate", "product",
    "transaction_type", "channel", "merchant_category",
    "kyc_document_type", "customer_segment", "fee_type",
]


def build_fx_rows(days: int = 365):
    """Daily FX history between CAD and each currency (random walk, simulated)."""
    rng = random.Random(42)
    rates = dict(d.FX_BASE_CAD)  # CAD per 1 unit
    start = date.today() - timedelta(days=days)
    rows = []
    for i in range(days + 1):
        day = start + timedelta(days=i)
        for cur in rates:
            rates[cur] *= 1 + rng.gauss(0, 0.002)
            r = rates[cur]
            rows.append((cur, "CAD", day, round(r, 8), "SIMULATED"))
            rows.append(("CAD", cur, day, round(1 / r, 8), "SIMULATED"))
    return rows


def _jobs():
    return {
        "currency": (
            "INSERT INTO ref.currency (currency_code, currency_name, symbol) VALUES (%s,%s,%s)",
            d.CURRENCIES,
        ),
        "country": (
            "INSERT INTO ref.country (country_code, iso3_code, country_name, is_high_risk, is_sanctioned) "
            "VALUES (%s,%s,%s,%s,%s)",
            d.COUNTRIES,
        ),
        "province": (
            "INSERT INTO ref.province (country_code, province_code, province_name) VALUES (%s,%s,%s)",
            d.PROVINCES,
        ),
        "city": (
            "INSERT INTO ref.city (province_id, city_name, postal_prefix, latitude, longitude) "
            "VALUES ((SELECT province_id FROM ref.province WHERE country_code=%s AND province_code=%s), "
            "%s,%s,%s,%s)",
            d.CITIES,
        ),
        "fx_rate": (
            "INSERT INTO ref.fx_rate (from_currency_code, to_currency_code, rate_date, rate, rate_source) "
            "VALUES (%s,%s,%s,%s,%s)",
            build_fx_rows(),
        ),
        "product": (
            "INSERT INTO ref.product (product_code, product_name, product_category, product_type, "
            "currency_code, default_monthly_fee, min_balance_required) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            d.PRODUCTS,
        ),
        "transaction_type": (
            "INSERT INTO ref.transaction_type (type_code, type_name, type_category, direction, is_cash) "
            "VALUES (%s,%s,%s,%s,%s)",
            d.TRANSACTION_TYPES,
        ),
        "channel": (
            "INSERT INTO ref.channel (channel_code, channel_name, is_digital) VALUES (%s,%s,%s)",
            d.CHANNELS,
        ),
        "merchant_category": (
            "INSERT INTO ref.merchant_category (mcc_code, mcc_description, category_group, is_high_risk) "
            "VALUES (%s,%s,%s,%s)",
            d.MERCHANT_CATEGORIES,
        ),
        "kyc_document_type": (
            "INSERT INTO ref.kyc_document_type (type_code, type_name, document_purpose, applies_to, has_expiry) "
            "VALUES (%s,%s,%s,%s,%s)",
            d.KYC_DOCUMENT_TYPES,
        ),
        "customer_segment": (
            "INSERT INTO ref.customer_segment (segment_code, segment_name, applies_to, description) "
            "VALUES (%s,%s,%s,%s)",
            d.CUSTOMER_SEGMENTS,
        ),
        "fee_type": (
            "INSERT INTO ref.fee_type (fee_code, fee_name, fee_category, calculation_method, "
            "default_amount, currency_code) VALUES (%s,%s,%s,%s,%s,%s)",
            d.FEE_TYPES,
        ),
    }


@router.post("/seed")
def seed():
    """Seed all ref tables. Tables that already have rows are skipped (safe to re-run)."""
    result = {}
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                for table, (sql, rows) in _jobs().items():
                    cur.execute(f"SELECT count(*) FROM ref.{table}")
                    n = cur.fetchone()[0]
                    if n:
                        result[table] = f"skipped ({n} rows already)"
                        continue
                    cur.executemany(sql, rows)
                    result[table] = f"inserted {len(rows)}"
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Seed failed, nothing was saved: {e}")
    return result


@router.get("/counts")
def counts():
    out = {}
    with pool.connection() as conn:
        for t in TABLES:
            out[t] = conn.execute(f"SELECT count(*) FROM ref.{t}").fetchone()[0]
    return out