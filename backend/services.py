"""Shared database operations used by the API and the sample-data loader."""
import secrets

from commission import Ledger
from db import fetch, get_settings, now_iso


def new_id(prefix: str) -> str:
    return prefix + secrets.token_hex(5)


def audit(conn, who: str, action: str, detail: str = ""):
    conn.execute("INSERT INTO audit_log(at, who, action, detail) VALUES (?, ?, ?, ?)", (now_iso(), who, action, detail))


def load_ledger(conn, cur_month=None) -> Ledger:
    return Ledger(
        get_settings(conn),
        fetch(conn, "SELECT * FROM clients"),
        fetch(conn, "SELECT * FROM payments"),
        fetch(conn, "SELECT * FROM statements"),
        fetch(conn, "SELECT * FROM adjustments"),
        fetch(conn, "SELECT * FROM payouts"),
        cur_month,
    )


def approve_statement(conn, ledger: Ledger, affiliate_id: str, month: str, who: str, at: str | None = None) -> dict:
    """Lock a month's calculation as an approved statement (snapshot of revenue, rate and amounts)."""
    c = ledger.calc(affiliate_id, month)
    conn.execute(
        """INSERT INTO statements(affiliate_id, month, status, revenue, rate, tier, gross, adj, final, approved_at, approved_by)
           VALUES (?, ?, 'approved', ?, ?, ?, ?, ?, ?, ?, ?)""",
        (affiliate_id, month, c["rev"], c["rate"], c["tier"], c["gross"], c["adj"], c["final"], at or now_iso(), who),
    )
    return c
