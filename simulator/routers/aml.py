# AML endpoints
import json
import random
from datetime import date, timedelta

from faker import Faker
from fastapi import APIRouter, HTTPException

from data import seed_data as s
from db import pool
from utils import rand_date, skipped, table_count

router = APIRouter(prefix="/aml", tags=["aml"])
TABLES = ["aml_rule", "watchlist"]


def build_watchlist_rows(rng, fake, n=None):
    n = n or s.WATCHLIST_SIZE
    rows = []
    for i in range(1, n + 1):
        country = rng.choice(s.WATCHLIST_RISKY_COUNTRIES) if rng.random() < 0.75 \
            else rng.choice(s.WATCHLIST_OTHER_COUNTRIES)
        listed = rand_date(rng, date(2010, 1, 1), date(2025, 6, 30))
        if rng.random() < 0.75:
            first, last = fake.first_name(), fake.last_name()
            name, etype = f"{first} {last}", "PERSON"
            variants = [f"{first[0]}. {last}", f"{last}, {first}"]
            aliases = "; ".join(rng.sample(variants, rng.randint(0, 2))) or None
            dob = rand_date(rng, date(1945, 1, 1), date(1998, 12, 31))
        else:
            base = fake.last_name()
            name = f"{base} {rng.choice(s.ORG_WORDS)} {rng.choice(s.ORG_SUFFIX)}"
            etype, dob = "ORGANIZATION", None
            aliases = rng.choice([None, f"{base} Group"])
        delisted = listed + timedelta(days=rng.randint(200, 1500)) if rng.random() < 0.08 else None
        rows.append((rng.choice(s.WATCHLIST_NAMES), f"SIM-{i:06d}", name, etype, aliases, dob,
                     country, listed, delisted, delisted is None))
    return rows


def _seed(cur):
    rng = random.Random(42)
    Faker.seed(42)
    fake = Faker("en_US")
    result = {}

    n = table_count(cur, "aml", "aml_rule")
    if n:
        result["aml_rule"] = skipped(n)
    else:
        rows = [(c, nm, t, desc, sev, thr, lb, json.dumps(p), s.AML_RULES_FROM)
                for c, nm, t, desc, sev, thr, lb, p in s.AML_RULES]
        cur.executemany(
            "INSERT INTO aml.aml_rule (rule_code, rule_name, rule_type, description, severity, "
            "threshold_amount, lookback_days, threshold_params, effective_from) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)",
            rows,
        )
        result["aml_rule"] = f"inserted {len(rows)}"

    n = table_count(cur, "aml", "watchlist")
    if n:
        result["watchlist"] = skipped(n)
    else:
        rows = build_watchlist_rows(rng, fake)
        cur.executemany(
            "INSERT INTO aml.watchlist (list_name, list_source_id, entity_name, entity_type, aliases, "
            "date_of_birth, country_code, listed_date, delisted_date, is_active) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            rows,
        )
        result["watchlist"] = f"inserted {len(rows)}"
    return result


@router.post("/seed")
def seed():
    """Seed AML rules and the (simulated) watchlist."""
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                return _seed(cur)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Seed failed, nothing was saved: {e}")


@router.get("/counts")
def counts():
    with pool.connection() as conn:
        return {t: conn.execute(f"SELECT count(*) FROM aml.{t}").fetchone()[0] for t in TABLES}