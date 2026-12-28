# Operations endpoints
import random
import re
from datetime import date, timedelta

from faker import Faker
from fastapi import APIRouter, HTTPException

from data import ops_data as o
from db import pool

router = APIRouter(prefix="/ops", tags=["ops"])

TABLES = ["region", "branch", "atm_terminal", "employee"]
LETTERS = "ABCEGHJKLMNPRSTVWXYZ"


# ---------- helpers ----------
def _rand_date(rng, start: date, end: date) -> date:
    if end <= start:
        return start
    return start + timedelta(days=rng.randint(0, (end - start).days))


def _postal(rng, prefix: str) -> str:
    return f"{prefix} {rng.randint(0, 9)}{rng.choice(LETTERS)}{rng.randint(0, 9)}"


def _phone(rng, prov: str) -> str:
    area = rng.choice(o.AREA_CODES.get(prov, ["416"]))
    return f"+1 {area} {rng.randint(200, 999)}-{rng.randint(0, 9999):04d}"


# ---------- pure row builders (no DB) ----------
def build_branch_rows(cities, region_ids, rng, fake):
    """cities: list of (city_id, city_name, province_code, postal_prefix)."""
    by_name = {c[1]: c for c in cities}
    rows, n = [], 0
    for city_name, (district, count) in o.CITY_BRANCHES.items():
        city_id, _, prov, prefix = by_name[city_name]
        for i in range(count):
            n += 1
            if n == 1:  # Toronto is first -> head office
                name = "Toronto - Bay Street (Head Office)"
            else:
                name = f"{city_name} - {o.BRANCH_SUFFIXES[i]}"
            rows.append((
                str(10000 + n), name, region_ids[district], city_id,
                fake.street_address(), _postal(rng, prefix), _phone(rng, prov),
                _rand_date(rng, date(1990, 1, 1), date(2022, 12, 31)), "OPEN",
            ))
    return rows


def build_atm_rows(branches, city_ids, rng):
    """branches: list of (branch_id, city_id, open_date)."""
    rows, n = [], 0

    def status():
        r = rng.random()
        return "ACTIVE" if r < 0.90 else ("OUT_OF_SERVICE" if r < 0.97 else "REMOVED")

    for branch_id, city_id, open_date in branches:
        n += 1
        rows.append((
            f"ATM{n:06d}", branch_id, city_id, "Branch lobby",
            _rand_date(rng, open_date, open_date + timedelta(days=365)),
            status(), rng.random() < 0.8,
        ))
    for city_name, (_, count) in o.CITY_BRANCHES.items():
        for _ in range(max(1, round(count * 0.9))):
            n += 1
            rows.append((
                f"ATM{n:06d}", None, city_ids[city_name], rng.choice(o.OFFSITE_LOCATIONS),
                _rand_date(rng, date(2008, 1, 1), date(2024, 12, 31)),
                status(), rng.random() < 0.2,
            ))
    return rows


def build_employee_rows(branches, rng, fake):
    """branches: list of (branch_id, open_date, branch_name).
    Returns (top_rows, sub_rows): top have no manager, sub report to their branch manager."""
    today = date.today()
    top, sub, seq = [], [], 0
    used_emails = set()

    def make(branch_id, open_date, role, manager_number=None):
        nonlocal seq
        seq += 1
        number = f"E{seq:06d}"
        first, last = fake.first_name(), fake.last_name()
        local = re.sub(r"[^a-z0-9.]", "", f"{first}.{last}".lower())
        email = f"{local}.{seq}@bankflow.example"
        used_emails.add(email)
        hire = _rand_date(rng, max(open_date, date(2005, 1, 1)), today - timedelta(days=200))
        term = None
        if role != "BRANCH_MANAGER" and rng.random() < 0.05:
            term = hire + timedelta(days=rng.randint(90, max(91, (today - hire).days - 1)))
        row = (number, first, last, email, branch_id, o.JOB_TITLES[role], role, hire, term, term is None)
        return number, row

    head_office = None
    for branch_id, open_date, name in branches:
        if "Head Office" in name:
            head_office = (branch_id, open_date)
        mgr_no, mgr_row = make(branch_id, open_date, "BRANCH_MANAGER")
        top.append(mgr_row)
        staff = (["TELLER"] * rng.randint(3, 5) + ["RELATIONSHIP_MANAGER"] * rng.randint(1, 2)
                 + ["LOAN_OFFICER"] + (["KYC_OFFICER"] if rng.random() < 0.5 else []))
        for role in staff:
            _, row = make(branch_id, open_date, role)
            sub.append((mgr_no, row))

    for role, count in o.CENTRAL_TEAMS.items():
        for _ in range(count):
            _, row = make(head_office[0], head_office[1], role)
            top.append(row)
    return top, sub


# ---------- seeding ----------
def _count(cur, table):
    cur.execute(f"SELECT count(*) FROM ops.{table}")
    return cur.fetchone()[0]


def _seed_all(cur):
    rng = random.Random(42)
    Faker.seed(42)
    fake = Faker("en_CA")
    result = {}

    # region
    n = _count(cur, "region")
    if n:
        result["region"] = f"skipped ({n} rows already)"
    else:
        cur.executemany(
            "INSERT INTO ops.region (region_code, region_name, parent_region_id, country_code, region_level) "
            "VALUES (%s,%s,(SELECT region_id FROM ops.region WHERE region_code=%s),'CA',%s)",
            [(c, nm, parent, lvl) for c, nm, parent, lvl in o.REGIONS],
        )
        result["region"] = f"inserted {len(o.REGIONS)}"

    # branch
    n = _count(cur, "branch")
    if n:
        result["branch"] = f"skipped ({n} rows already)"
    else:
        cur.execute(
            "SELECT c.city_id, c.city_name, p.province_code, c.postal_prefix "
            "FROM ref.city c JOIN ref.province p ON p.province_id = c.province_id "
            "WHERE p.country_code = 'CA'"
        )
        cities = cur.fetchall()
        cur.execute("SELECT region_code, region_id FROM ops.region")
        region_ids = dict(cur.fetchall())
        rows = build_branch_rows(cities, region_ids, rng, fake)
        cur.executemany(
            "INSERT INTO ops.branch (branch_code, branch_name, region_id, city_id, address_line, "
            "postal_code, phone, open_date, branch_status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            rows,
        )
        result["branch"] = f"inserted {len(rows)}"

    # atm_terminal
    n = _count(cur, "atm_terminal")
    if n:
        result["atm_terminal"] = f"skipped ({n} rows already)"
    else:
        cur.execute("SELECT branch_id, city_id, open_date FROM ops.branch ORDER BY branch_id")
        branches = cur.fetchall()
        cur.execute("SELECT city_name, city_id FROM ref.city")
        city_ids = dict(cur.fetchall())
        rows = build_atm_rows(branches, city_ids, rng)
        cur.executemany(
            "INSERT INTO ops.atm_terminal (terminal_code, branch_id, city_id, location_description, "
            "install_date, atm_status, is_cash_deposit_enabled) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            rows,
        )
        result["atm_terminal"] = f"inserted {len(rows)}"

    # employee
    n = _count(cur, "employee")
    if n:
        result["employee"] = f"skipped ({n} rows already)"
    else:
        cur.execute("SELECT branch_id, open_date, branch_name FROM ops.branch ORDER BY branch_id")
        branches = cur.fetchall()
        top, sub = build_employee_rows(branches, rng, fake)
        cols = ("employee_number, first_name, last_name, email, branch_id, job_title, role_type, "
                "hire_date, termination_date, is_active")
        cur.executemany(f"INSERT INTO ops.employee ({cols}) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", top)
        cur.executemany(
            f"INSERT INTO ops.employee ({cols}, manager_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,"
            "(SELECT employee_id FROM ops.employee WHERE employee_number=%s))",
            [row + (mgr,) for mgr, row in sub],
        )
        result["employee"] = f"inserted {len(top) + len(sub)}"
    return result


@router.post("/seed")
def seed():
    """Seed region, branch, ATM, employee. Tables that already have rows are skipped."""
    try:
        with pool.connection() as conn:
            with conn.cursor() as cur:
                return _seed_all(cur)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Seed failed, nothing was saved: {e}")


@router.get("/counts")
def counts():
    out = {}
    with pool.connection() as conn:
        for t in TABLES:
            out[t] = conn.execute(f"SELECT count(*) FROM ops.{t}").fetchone()[0]
    return out