"""Sample data and database maintenance.

Usage:
    python backend/seed.py --sample            # replace all program data with the sample program
    python backend/seed.py --wipe              # delete all program data (keeps admin logins)
    python backend/seed.py --create-admin EMAIL PASSWORD
    python backend/seed.py --set-password EMAIL PASSWORD   # reset any user's password (admin or partner)
"""
import argparse
import json
import sys
from datetime import date, timedelta

import timeutil

from werkzeug.security import generate_password_hash

from commission import add_month, business_days_after, current_month
from db import connect, init_schema, now_iso
from services import approve_statement, audit, load_ledger

SAMPLE_PASSWORD = "Partner@123"

DATA_TABLES = ["audit_log", "payouts", "adjustments", "statements", "payments", "leads", "clients"]


def wipe(conn):
    """Delete all program data. Admin logins and settings are kept."""
    for t in DATA_TABLES:
        conn.execute(f"DELETE FROM {t}")
    conn.execute("DELETE FROM password_resets WHERE user_id IN (SELECT id FROM users WHERE role = 'affiliate')")
    conn.execute("DELETE FROM users WHERE role = 'affiliate'")
    conn.execute("DELETE FROM affiliates")


def create_admin(conn, email, password):
    conn.execute(
        "INSERT INTO users(email, password_hash, role, created_at) VALUES (?, ?, 'admin', ?)",
        (email.strip().lower(), generate_password_hash(password), now_iso()),
    )


def load_sample(conn, today: date | None = None):
    """Replace program data with a sample: 5 affiliates, 12 clients, the last 6 months of payments."""
    today = today or timeutil.today()
    cur = current_month(today)
    M = [add_month(cur, k) for k in range(-5, 1)]          # six months ending this month
    wipe(conn)

    affs = [
        ("a1", "Rohan Mehta", "rohan.mehta@example.com", "98200 11223", "AFF1024", "active", -7, "Bank transfer", "", "HDFC Bank", "50100234567812", "HDFC0001234", "ABCPM1234K", ""),
        ("a2", "Priya Nair", "priya.nair@example.com", "98450 33441", "AFF1031", "active", -6, "UPI", "priyanair@okicici", "", "", "", "BQRPN5521L", ""),
        ("a3", "Arjun Kapoor", "arjun.k@example.com", "99100 77812", "AFF1047", "active", -6, "UPI", "arjunk@oksbi", "", "", "", "CKLPK7810M", ""),
        ("a4", "Sneha Iyer", "sneha@growthcircle.example", "90040 55120", "AFF1052", "active", -7, "Bank transfer", "", "ICICI Bank", "002301556677", "ICIC0000023", "DEFPI4402Q", "27DEFPI4402Q1Z5"),
        ("a5", "Vikram Rao", "vikram.rao@example.com", "97300 66190", "AFF1066", "pending", 0, "UPI", "", "", "", "", "", ""),
    ]
    for a in affs:
        joined = (today - timedelta(days=4)).isoformat() if a[6] == 0 else add_month(cur, a[6]) + "-12"
        note = "Runs a WhatsApp community of 400+ D2C founders." if a[0] == "a5" else ""
        conn.execute(
            """INSERT INTO affiliates(id, name, email, phone, code, status, joined, payout_method, upi, bank_name, acct, ifsc, pan, gstin, note)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (*a[:6], joined, *a[7:], note),
        )
        conn.execute(
            "INSERT INTO users(email, password_hash, role, affiliate_id, created_at) VALUES (?, ?, 'affiliate', ?, ?)",
            (a[2], generate_password_hash(SAMPLE_PASSWORD), a[0], now_iso()),
        )

    # id, name, services, affiliate, referred (month offset, day), monthly fee, status
    clients = [
        ("c1", "ABC Technologies", ["SEO"], "a1", (-6, 10), 50000, "active"),
        ("c2", "XYZ Solutions", ["Google Ads"], "a1", (-6, 25), 30000, "active"),
        ("c3", "PQR Industries", ["SEO", "Content"], "a1", (-5, 15), 75000, "active"),
        ("c4", "Kaveri Organics", ["Meta Ads", "Social Media"], "a1", (-4, 4), 145000, "active"),
        ("c5", "Bluewave Dental", ["Local SEO"], "a2", (-5, 1), 65000, "active"),
        ("c6", "UrbanNest Realty", ["Google Ads", "Web Design"], "a2", (-3, 12), 58000, "active"),
        ("c7", "Nimbus Fitness", ["Social Media"], "a3", (-5, 20), 42000, "inactive"),
        ("c8", "Saffron Table", ["Local SEO", "Meta Ads"], "a3", (-2, 5), 60000, "active"),
        ("c9", "Helix Pharma Labs", ["SEO", "Content"], "a4", (-7, 20), 220000, "active"),
        ("c10", "TrueNorth Logistics", ["Google Ads"], "a4", (-6, 8), 180000, "active"),
        ("c11", "Mosaic Interiors", ["Web Design", "SEO"], "a4", (-4, 18), 125000, "active"),
        ("c12", "Peak Edu Academy", ["Meta Ads", "Google Ads"], "a4", (-3, 28), 140000, "active"),
    ]
    n = 1
    for cid, name, services, aff, (off, day), fee, status in clients:
        start = add_month(cur, off)
        conn.execute(
            "INSERT INTO clients(id, name, services, affiliate_id, referred, status, attribution) VALUES (?,?,?,?,?,?, 'approved')",
            (cid, name, json.dumps(services), aff, f"{start}-{day:02d}", status),
        )
        for i, m in enumerate(M):
            if m < start or (m == start and day >= 12):
                continue
            if cid == "c7" and i > 2:          # client stopped paying after month 3
                continue
            pay_day = 5 + (n * 7) % 12
            if m == cur and pay_day > today.day:
                continue
            wobble = 1 + (((n * 13) % 9) - 4) / 100
            eligible = round(fee * wobble / 100) * 100
            ad = round(eligible * 0.6 / 1000) * 1000 if any("Ads" in s for s in services) else 0
            gst = round(eligible * 0.18)
            conn.execute(
                """INSERT INTO payments(id, client_id, date, ref, type, received, gst, ad_spend, pass_through, eligible, note)
                   VALUES (?,?,?,?, 'payment', ?,?,?,0,?, '')""",
                (f"p{n}", cid, f"{m}-{pay_day:02d}", f"DRZ-INV-{2600 + n}", eligible + gst + ad, gst, ad, eligible),
            )
            n += 1
    conn.execute(
        """INSERT INTO payments(id, client_id, date, ref, type, received, gst, ad_spend, pass_through, eligible, note)
           VALUES ('p-refund', 'c2', ?, 'DRZ-CN-0031', 'refund', -7080, -1080, 0, 0, -6000, 'Partial refund — paused campaign week')""",
        (f"{M[4]}-22",),
    )

    lead_day = lambda k: max(today - timedelta(days=k), date(today.year, today.month, 1)).isoformat()
    conn.execute(
        """INSERT INTO leads(id, affiliate_id, company, contact, email, phone, services, notes, submitted, status)
           VALUES ('l1','a2','Coastline Resorts','Meera Pillai','meera@coastline.example','94470 12345',?, 'Wants to start next month.', ?, 'pending'),
                  ('l2','a3','Brewhouse 27','Kabir Sethi','kabir@brewhouse.example','98111 22334',?, '', ?, 'pending')""",
        (json.dumps(["SEO", "Meta Ads"]), lead_day(5), json.dumps(["Local SEO"]), lead_day(2)),
    )

    # Months 1-4 approved; months 1-3 paid; month 4 only Sneha's payout is processing.
    ledger = load_ledger(conn, cur)
    for a in ["a1", "a2", "a3", "a4"]:
        for m in M[:4]:
            if ledger.calc(a, m)["rev"]:
                approve_statement(conn, ledger, a, m, "Admin (sample)", f"{add_month(m, 1)}-05T10:00:00")
    ledger = load_ledger(conn, cur)
    for a in ["a1", "a2", "a3", "a4"]:
        for m in M[:4]:
            c = ledger.calc(a, m)
            if not c["locked"] or (m == M[3] and a != "a4"):
                continue
            paid = m != M[3]
            pid = f"po{a}{m.replace('-', '')}"
            method = conn.execute("SELECT payout_method FROM affiliates WHERE id = ?", (a,)).fetchone()["payout_method"]
            conn.execute(
                "INSERT INTO payouts(id, affiliate_id, periods, amount, tds, date, method, ref, status) VALUES (?,?,?,?,0,?,?,?,?)",
                (pid, a, json.dumps([m]), c["final"], business_days_after(m, 11 if paid else 9), method,
                 f"UTR6{a[1:]}{m[5:]}4471" if paid else "", "paid" if paid else "processing"),
            )
            conn.execute("UPDATE statements SET payout_id = ?, status = ? WHERE affiliate_id = ? AND month = ?",
                         (pid, "paid" if paid else "approved", a, m))
    conn.execute(
        "INSERT INTO adjustments(affiliate_id, month, amount, reason, created_at, created_by) VALUES ('a1', ?, -1200, ?, ?, 'Admin (sample)')",
        (M[4], f"Credit note on XYZ Solutions ({M[3]})", now_iso()),
    )
    audit(conn, "System", "Sample data loaded", "5 affiliates, 12 clients, 6 months of payments")


def main():
    from config import Config
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sample", action="store_true")
    p.add_argument("--wipe", action="store_true")
    p.add_argument("--create-admin", nargs=2, metavar=("EMAIL", "PASSWORD"))
    p.add_argument("--set-password", nargs=2, metavar=("EMAIL", "PASSWORD"))
    args = p.parse_args()
    conn = connect(Config.DATABASE)
    init_schema(conn)
    if args.create_admin:
        if len(args.create_admin[1]) < 8:
            sys.exit("Password must be at least 8 characters.")
        create_admin(conn, *args.create_admin)
        print("Admin created:", args.create_admin[0])
    if args.set_password:
        email, pw = args.set_password[0].strip().lower(), args.set_password[1]
        if len(pw) < 8:
            sys.exit("Password must be at least 8 characters.")
        row = conn.execute("SELECT id, role FROM users WHERE email = ?", (email,)).fetchone()
        if not row:
            sys.exit(f"No user with email {email}.")
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(pw), row["id"]))
        conn.execute("UPDATE password_resets SET used_at = ? WHERE user_id = ? AND used_at IS NULL", (now_iso(), row["id"]))
        print(f"Password updated for {email} ({row['role']}).")
    if args.wipe:
        wipe(conn)
        print("All program data deleted.")
    if args.sample:
        load_sample(conn)
        print(f"Sample data loaded. Affiliate logins use password {SAMPLE_PASSWORD}")
    conn.commit()
    if not (args.sample or args.wipe or args.create_admin or args.set_password):
        p.print_help()


if __name__ == "__main__":
    main()
