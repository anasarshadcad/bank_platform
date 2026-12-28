"""Online/mobile banking login events (risk.login_event)."""
from datetime import timedelta
import secrets

from engine import transactions as tx

rng = tx.rng
FAIL_REASONS = ["Incorrect password", "Incorrect password", "Incorrect password", "Security answer incorrect", "Device not recognized"]


def _city_pools(t):
    pools = getattr(t, "_login_pools", None)
    if pools is None:
        seen = {m.city_id: m.country for m in t.merchants}
        pools = ([(c, k) for c, k in seen.items() if k == "CA"], [(c, k) for c, k in seen.items() if k != "CA"])
        t._login_pools = pools
    return pools


def _insert(cur, t, at, cust_id, device_id, channel, ip, city_id, country, status, reason, new_dev, new_loc):
    cur.execute("INSERT INTO risk.login_event (login_at, customer_id, device_id, channel_id, ip_address, city_id, country_code, "
                "login_status, failure_reason, is_new_device, is_new_location) VALUES (%s,%s,%s,%s,%s::inet,%s,%s,%s,%s,%s,%s)",
                (at, cust_id, device_id, t.channels[channel], ip, city_id, country, status, reason, new_dev, new_loc))


def login(cur, t, actor, at):
    """One login attempt (sometimes preceded by a couple of typos). Returns a label or None."""
    if not actor.devices and not tx.chance(0.75):
        return None
    new_dev = (not actor.devices) or tx.chance(0.04)
    if new_dev:
        dtype = rng.choices(["MOBILE", "DESKTOP", "TABLET"], [70, 25, 5])[0]
        os_name = {"MOBILE": rng.choice(["iOS", "Android"]), "DESKTOP": rng.choice(["Windows", "macOS"]),
                   "TABLET": rng.choice(["iPadOS", "Android"])}[dtype]
        cur.execute("INSERT INTO cust.customer_device (customer_id, device_fingerprint, device_type, os_name, first_seen_at, last_seen_at, is_trusted) "
                    "VALUES (%s,%s,%s,%s,%s,%s,false) RETURNING device_id", (actor.customer_id, secrets.token_hex(16), dtype, os_name, at, at))
        device_id = cur.fetchone()[0]
    else:
        d = rng.choice(actor.devices)
        device_id, dtype = d["id"], d["type"]
    channel = "MOBILE" if dtype == "MOBILE" else "WEB"

    ca, abroad = _city_pools(t)
    r = rng.random()
    if r < 0.93:
        city, country = actor.city_id, "CA"
    elif r < 0.98:
        city, country = rng.choice(ca)
    else:
        city, country = rng.choice(abroad)
    new_loc = city != actor.city_id
    ip = tx._ip()

    r = rng.random()
    if r < 0.005:
        status, reason = "LOCKED", "Too many failed attempts"
    elif r < 0.055:
        status, reason = "FAILED", rng.choice(FAIL_REASONS)
    else:
        status, reason = "SUCCESS", None
    streak = rng.randint(1, 2) if status == "SUCCESS" and tx.chance(0.03) else 0
    for i in range(streak):
        _insert(cur, t, at - timedelta(seconds=30 * (streak - i)), actor.customer_id, device_id, channel, ip, city, country,
                "FAILED", rng.choice(FAIL_REASONS), new_dev, new_loc)
    _insert(cur, t, at, actor.customer_id, device_id, channel, ip, city, country, status, reason, new_dev, new_loc)
    if status == "SUCCESS" and not new_dev:
        cur.execute("UPDATE cust.customer_device SET last_seen_at = %s WHERE device_id = %s", (at, device_id))
    return f"login_{status.lower()}"