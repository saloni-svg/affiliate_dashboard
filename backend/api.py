"""JSON API.

GET  /api/state            everything the signed-in user may see (affiliates: only their own data)
POST /api/action/<name>    one change; returns the refreshed state

Every action checks the role, validates input on the server, writes an audit-log entry
and runs in a single transaction.
"""
import csv
import io
import json
import re
from datetime import date

from flask import Blueprint, current_app, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

import resets
import seed
import timeutil
from auth import check_csrf, current_user, refresh_user, who_label
from commission import r2, month_of
from db import IntegrityError, fetch, get_db, get_settings, now_iso, set_setting
from services import approve_statement, audit, load_ledger, new_id

bp = Blueprint("api", __name__, url_prefix="/api")

SERVICES = ["SEO", "Local SEO", "Google Ads", "Meta Ads", "Social Media", "Web Design", "Content"]
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
CODE_RE = re.compile(r"^[A-Z0-9_-]{3,20}$")


class ActionError(Exception):
    """A user-facing validation error."""


ACTIONS = {}


def action(name, admin=True):
    def deco(fn):
        ACTIONS[name] = (admin, fn)
        return fn
    return deco


# ---------------------------------------------------------------- helpers
def s(d, key, label=None, required=False, maxlen=200) -> str:
    v = str(d.get(key) or "").strip()
    if required and not v:
        raise ActionError(f"{label or key} is required.")
    if len(v) > maxlen:
        raise ActionError(f"{label or key} is too long.")
    return v


def num(d, key, label=None, default=0.0) -> float:
    v = d.get(key, default)
    if v in (None, ""):
        v = default
    try:
        return r2(float(v))
    except (TypeError, ValueError):
        raise ActionError(f"{label or key} must be a number.")


def valid_date(v, label="Date") -> str:
    try:
        return date.fromisoformat(v).isoformat()
    except (TypeError, ValueError):
        raise ActionError(f"{label} must be a valid date.")


def one(conn, sql, *args):
    r = conn.execute(sql, args).fetchone()
    return dict(r) if r else None


def must(conn, table, id_, label):
    row = one(conn, f"SELECT * FROM {table} WHERE id = ?", id_)
    if not row:
        raise ActionError(f"{label} not found.")
    return row


def services_of(d):
    return json.dumps([x for x in (d.get("services") or []) if x in SERVICES])


def affiliate_for(conn, u, d) -> dict:
    """Affiliates act on themselves; admins name the affiliate."""
    aid = u["affiliate_id"] if u["role"] == "affiliate" else d.get("affiliateId")
    return must(conn, "affiliates", aid, "Affiliate")


def inr(x) -> str:
    return f"₹{x:,.2f}".replace(".00", "")


# ---------------------------------------------------------------- state
def build_state(conn, u) -> dict:
    ledger = load_ledger(conn)
    if u["role"] == "admin":
        affiliates = fetch(conn, "SELECT * FROM affiliates ORDER BY joined, name")
        clients = fetch(conn, "SELECT * FROM clients ORDER BY referred")
        leads = fetch(conn, "SELECT * FROM leads ORDER BY submitted DESC")
        payments = fetch(conn, "SELECT * FROM payments ORDER BY date")
        payouts = fetch(conn, "SELECT * FROM payouts")
        log = fetch(conn, "SELECT * FROM audit_log ORDER BY id DESC LIMIT 500")
    else:
        aid = u["affiliate_id"]
        affiliates = fetch(conn, "SELECT * FROM affiliates WHERE id = ?", aid)
        for a in affiliates:
            a.pop("note", None)                      # internal admin note stays private
        clients = fetch(conn, "SELECT * FROM clients WHERE affiliate_id = ? ORDER BY referred", aid)
        leads = fetch(conn, "SELECT * FROM leads WHERE affiliate_id = ? ORDER BY submitted DESC", aid)
        payments, log = [], []
        payouts = fetch(conn, "SELECT * FROM payouts WHERE affiliate_id = ?", aid)
    calcs = ledger.all_calcs([a["id"] for a in affiliates])
    if u["role"] != "admin":                         # don't leak payout rows of others via calcs
        for c in calcs.values():
            c["per"] = {k: v for k, v in c["per"].items() if any(cl["id"] == k for cl in clients)}
    return {
        "me": {"role": u["role"], "affiliateId": u["affiliate_id"], "email": u["email"], "name": u.get("name") or "Admin"},
        "settings": get_settings(conn), "services": SERVICES,
        "affiliates": affiliates, "clients": clients, "leads": leads, "payments": payments,
        "payouts": payouts, "audit": log, "months": ledger.months(), "curMonth": ledger.cur, "calcs": calcs,
        "resetRequests": [r for r in resets.waiting_for_admin(conn) if r["userId"] != u["id"]] if u["role"] == "admin" else [],
        "emailOn": resets.email_enabled(),
    }


@bp.get("/state")
def state():
    u = current_user()
    if not u:
        return jsonify(ok=False, error="Please sign in again."), 401
    return jsonify(build_state(get_db(), u))


@bp.post("/action/<name>")
def run_action(name):
    u = current_user()
    if not u:
        return jsonify(ok=False, error="Your session has ended. Please sign in again."), 401
    if not check_csrf(request.headers.get("X-CSRF-Token")):
        return jsonify(ok=False, error="Security check failed. Reload the page and try again."), 403
    spec = ACTIONS.get(name)
    if not spec:
        return jsonify(ok=False, error="Unknown action."), 404
    admin_only, fn = spec
    if admin_only and u["role"] != "admin":
        return jsonify(ok=False, error="Only DigitalRyze admins can do that."), 403
    conn = get_db()
    try:
        message = fn(conn, u, request.get_json(silent=True) or {})
        conn.commit()
    except ActionError as e:
        conn.rollback()
        return jsonify(ok=False, error=str(e)), 400
    except IntegrityError:
        conn.rollback()
        return jsonify(ok=False, error="That conflicts with an existing record (duplicate email, code or reference)."), 400
    extra = {}
    if isinstance(message, dict):                  # an action can hand extra data back, e.g. a reset link
        extra, message = message, message.pop("message", None)
    return jsonify(ok=True, message=message, state=build_state(conn, refresh_user()), **extra)


# ---------------------------------------------------------------- affiliates
PROFILE_FIELDS = {"name": "name", "email": "email", "phone": "phone", "payoutMethod": "payout_method", "upi": "upi",
                  "bankName": "bank_name", "ifsc": "ifsc", "pan": "pan", "gstin": "gstin"}
ADMIN_FIELDS = {"code": "code", "status": "status", "joined": "joined", "note": "note"}
LABELS = {"name": "name", "email": "email", "phone": "phone", "payout_method": "payout method", "upi": "UPI",
          "bank_name": "bank", "acct": "account number", "ifsc": "IFSC", "pan": "PAN", "gstin": "GSTIN",
          "code": "referral code", "status": "status", "joined": "join date", "note": "note"}
SENSITIVE = {"acct", "pan", "upi"}


def clean_profile(conn, d, admin: bool, self_id=None) -> dict:
    v = {
        "name": s(d, "name", "Full name", True, 60),
        "email": s(d, "email", "Email", True, 80).lower(),
        "phone": s(d, "phone", "Phone", maxlen=20),
        "payout_method": s(d, "payoutMethod") or "UPI",
        "upi": s(d, "upi", "UPI ID", maxlen=60),
        "bank_name": s(d, "bankName", "Bank name", maxlen=60),
        "ifsc": s(d, "ifsc", maxlen=11).upper(),
        "pan": s(d, "pan", maxlen=10).upper(),
        "gstin": s(d, "gstin", maxlen=15).upper(),
    }
    if not EMAIL_RE.match(v["email"]):
        raise ActionError("Enter a valid email address.")
    if v["payout_method"] not in ("UPI", "Bank transfer"):
        raise ActionError("Payout method must be UPI or Bank transfer.")
    if v["pan"] and not PAN_RE.match(v["pan"]):
        raise ActionError("PAN should look like ABCDE1234F.")
    if v["ifsc"] and not IFSC_RE.match(v["ifsc"]):
        raise ActionError("IFSC should look like HDFC0001234.")
    acct = re.sub(r"\s", "", s(d, "acct", maxlen=24))
    if acct:
        if not acct.isdigit():
            raise ActionError("Account number should contain digits only.")
        v["acct"] = acct
    if admin:
        v["code"] = s(d, "code", "Referral code", True, 20).upper()
        if not CODE_RE.match(v["code"]):
            raise ActionError("Referral code: 3-20 letters, numbers, - or _.")
        v["status"] = s(d, "status") or "active"
        if v["status"] not in ("active", "pending", "suspended", "rejected"):
            raise ActionError("Unknown status.")
        v["joined"] = valid_date(s(d, "joined") or timeutil.today().isoformat(), "Partner since")
        v["note"] = s(d, "note", "Note", maxlen=300)
        if one(conn, "SELECT id FROM affiliates WHERE code = ? AND id IS DISTINCT FROM ?", v["code"], self_id):
            raise ActionError(f"Referral code {v['code']} is already in use.")
    if one(conn, "SELECT id FROM affiliates WHERE lower(email) = ? AND id IS DISTINCT FROM ?", v["email"], self_id) or \
       one(conn, "SELECT id FROM users WHERE lower(email) = ? AND (affiliate_id IS NULL OR affiliate_id IS DISTINCT FROM ?)", v["email"], self_id):
        raise ActionError("Another account already uses that email.")
    return v


def save_password(conn, affiliate_id, d, required: bool):
    pw = str(d.get("password") or "")
    if not pw and not required:
        return False
    if len(pw) < 8:
        raise ActionError("Password must be at least 8 characters.")
    if "confirm" in d and d.get("confirm") != pw:
        raise ActionError("Passwords don't match.")
    conn.execute("UPDATE users SET password_hash = ? WHERE affiliate_id = ?", (generate_password_hash(pw), affiliate_id))
    for r in conn.execute("SELECT id FROM users WHERE affiliate_id = ?", (affiliate_id,)).fetchall():
        resets.close_all(conn, r["id"])             # old reset links stop working
    return True


def apply_update(conn, u, old: dict, v: dict, pw_changed: bool, action_name: str):
    changes = []
    for k, val in v.items():
        if (old.get(k) or "") != val:
            changes.append(f"{LABELS[k]} updated" if k in SENSITIVE else f"{LABELS[k]}: {old.get(k) or '—'} → {val or '—'}")
    if pw_changed:
        changes.append("password reset")
    if not changes:
        return "No changes to save."
    cols = ", ".join(f"{k} = ?" for k in v)
    conn.execute(f"UPDATE affiliates SET {cols} WHERE id = ?", (*v.values(), old["id"]))
    conn.execute("UPDATE users SET email = ? WHERE affiliate_id = ?", (v["email"], old["id"]))
    audit(conn, who_label(u), action_name, f"{v['name']} — " + "; ".join(changes))
    return "Details saved."


@action("affiliate.save")
def affiliate_save(conn, u, d):
    aid = d.get("id")
    if aid:
        old = must(conn, "affiliates", aid, "Affiliate")
        v = clean_profile(conn, d, admin=True, self_id=aid)
        pw = save_password(conn, aid, d, required=False)
        return apply_update(conn, u, old, v, pw, "Affiliate edited")
    v = clean_profile(conn, d, admin=True)
    v["id"] = new_id("a")
    v.setdefault("acct", "")
    conn.execute(f"INSERT INTO affiliates({', '.join(v)}) VALUES ({', '.join('?' * len(v))})", tuple(v.values()))
    conn.execute("INSERT INTO users(email, password_hash, role, affiliate_id, created_at) VALUES (?, '!', 'affiliate', ?, ?)",
                 (v["email"], v["id"], now_iso()))
    save_password(conn, v["id"], d, required=True)
    audit(conn, who_label(u), "Affiliate added", f"{v['name']} ({v['code']}) · {v['status']}")
    return f"{v['name']} added. They can sign in with {v['email']}."


@action("account.update", admin=False)
def account_update(conn, u, d):
    a = affiliate_for(conn, u, d)
    v = clean_profile(conn, d, admin=False, self_id=a["id"])
    pw = save_password(conn, a["id"], d, required=False)
    return apply_update(conn, u, a, v, pw, "Account details updated")


@action("affiliate.status")
def affiliate_status(conn, u, d):
    a = must(conn, "affiliates", d.get("id"), "Affiliate")
    new = d.get("status")
    if new not in ("active", "suspended", "rejected"):
        raise ActionError("Unknown status.")
    reason = s(d, "reason", "Reason", required=new != "active", maxlen=160)
    conn.execute("UPDATE affiliates SET status = ? WHERE id = ?", (new, a["id"]))
    verb = {"active": "approved" if a["status"] == "pending" else "reactivated"}.get(new, new)
    audit(conn, who_label(u), f"Affiliate {verb}", a["name"] + (f" — {reason}" if reason else ""))


@action("affiliate.resetLink")
def affiliate_reset_link(conn, u, d):
    """Create a password reset link for a partner; the admin sends it to them (or it's emailed)."""
    a = must(conn, "affiliates", d.get("id"), "Affiliate")
    if a["status"] == "rejected":
        raise ActionError("Rejected affiliates can't sign in, so they can't reset a password.")
    user = one(conn, "SELECT id, email FROM users WHERE affiliate_id = ?", a["id"])
    if not user:
        raise ActionError("This affiliate has no sign-in account.")
    token = resets.create(conn, user["id"], "admin")
    resets.answered_by_admin(conn, user["id"])
    link = current_app.reset_link(token, "affiliate")
    sent = bool(d.get("email")) and resets.send_link(user["email"], a["name"], link, by_admin=True)
    if sent:
        resets.mark_emailed(conn, token)
    audit(conn, who_label(u), "Password reset link created", f"{a['name']} — " + ("emailed to " + user["email"] if sent else "to send by hand"))
    return {"message": f"Reset link emailed to {user['email']}." if sent else None, "link": None if sent else link,
            "hours": resets.ADMIN_HOURS, "email": user["email"]}


@action("admin.resetLink")
def admin_reset_link(conn, u, d):
    """Create a password reset link for another admin who asked for one."""
    user = one(conn, "SELECT id, email, role FROM users WHERE id = ?", d.get("userId"))
    if not user or user["role"] != "admin":
        raise ActionError("Admin account not found.")
    if user["id"] == u["id"]:
        raise ActionError("To change your own password, use Settings → Your admin password.")
    token = resets.create(conn, user["id"], "admin")
    resets.answered_by_admin(conn, user["id"])
    link = current_app.reset_link(token, "admin")
    sent = bool(d.get("email")) and resets.send_link(user["email"], "", link, team=True, by_admin=True)
    if sent:
        resets.mark_emailed(conn, token)
    audit(conn, who_label(u), "Password reset link created", f"Admin {user['email']} — " + ("emailed" if sent else "to send by hand"))
    return {"message": f"Reset link emailed to {user['email']}." if sent else None, "link": None if sent else link,
            "hours": resets.ADMIN_HOURS, "email": user["email"]}


@action("affiliate.delete")
def affiliate_delete(conn, u, d):
    a = must(conn, "affiliates", d.get("id"), "Affiliate")
    reason = s(d, "reason", "Reason", True, 160)
    for t in ("clients", "payouts", "statements", "adjustments"):
        if one(conn, f"SELECT 1 FROM {t} WHERE affiliate_id = ?", a["id"]):
            raise ActionError("This affiliate has clients or commission history — suspend them instead.")
    conn.execute("DELETE FROM leads WHERE affiliate_id = ?", (a["id"],))
    conn.execute("DELETE FROM users WHERE affiliate_id = ?", (a["id"],))
    conn.execute("DELETE FROM affiliates WHERE id = ?", (a["id"],))
    audit(conn, who_label(u), "Affiliate deleted", f"{a['name']} ({a['code']}) — {reason}")


# ---------------------------------------------------------------- referrals & clients
def duplicate_of(conn, name, ignore_lead=None):
    n = name.strip().lower()
    c = one(conn, "SELECT name FROM clients WHERE lower(name) = ?", n)
    if c:
        return c["name"]
    l = one(conn, "SELECT company FROM leads WHERE lower(company) = ? AND status != 'rejected' AND id IS DISTINCT FROM ?", n, ignore_lead)
    return l["company"] if l else ""


@action("lead.submit", admin=False)
def lead_submit(conn, u, d):
    a = affiliate_for(conn, u, d)
    if a["status"] != "active":
        raise ActionError("Your account must be active to submit referrals.")
    company = s(d, "company", "Company name", True, 80)
    dup = duplicate_of(conn, company)
    conn.execute(
        """INSERT INTO leads(id, affiliate_id, company, contact, email, phone, services, notes, submitted, status, dup_of)
           VALUES (?,?,?,?,?,?,?,?,?, 'pending', ?)""",
        (new_id("l"), a["id"], company, s(d, "contact", "Contact person", True, 60), s(d, "email", maxlen=80),
         s(d, "phone", maxlen=20), services_of(d), s(d, "notes", maxlen=400), timeutil.today().isoformat(), dup),
    )
    audit(conn, who_label(u), "Referral submitted", f"{a['name']} → {company}" + (" (possible duplicate)" if dup else ""))
    return "Submitted — flagged as a possible duplicate for review." if dup else "Referral submitted for review."


@action("lead.approve")
def lead_approve(conn, u, d):
    l = must(conn, "leads", d.get("id"), "Referral")
    if l["status"] != "pending":
        raise ActionError("This referral was already handled.")
    a = must(conn, "affiliates", d.get("affiliateId"), "Affiliate")
    name = s(d, "name", "Client name", True, 80)
    if one(conn, "SELECT 1 FROM clients WHERE lower(name) = ?", name.lower()):
        raise ActionError(f"A client named {name} already exists.")
    cid = new_id("c")
    conn.execute("INSERT INTO clients(id, name, services, affiliate_id, referred, status) VALUES (?,?,?,?,?, 'active')",
                 (cid, name, services_of(d), a["id"], timeutil.today().isoformat()))
    conn.execute("UPDATE leads SET status = 'approved', client_id = ? WHERE id = ?", (cid, l["id"]))
    audit(conn, who_label(u), "Referral approved", f"{name} → {a['name']}")


@action("lead.reject")
def lead_reject(conn, u, d):
    l = must(conn, "leads", d.get("id"), "Referral")
    reason = s(d, "reason", "Reason", True, 160)
    conn.execute("UPDATE leads SET status = 'rejected', reason = ? WHERE id = ?", (reason, l["id"]))
    audit(conn, who_label(u), "Referral rejected", f"{l['company']} — {reason}")


@action("client.add")
def client_add(conn, u, d):
    a = must(conn, "affiliates", d.get("affiliateId"), "Affiliate")
    name = s(d, "name", "Client name", True, 80)
    if duplicate_of(conn, name):
        raise ActionError(f"{name} already exists as a client or referral.")
    conn.execute("INSERT INTO clients(id, name, services, affiliate_id, referred, status) VALUES (?,?,?,?,?, 'active')",
                 (new_id("c"), name, services_of(d), a["id"], valid_date(d.get("date"), "Referral date")))
    audit(conn, who_label(u), "Client added", f"{name} → {a['name']}")


@action("client.reassign")
def client_reassign(conn, u, d):
    c = must(conn, "clients", d.get("id"), "Client")
    a = must(conn, "affiliates", d.get("affiliateId"), "Affiliate")
    reason = s(d, "reason", "Reason", True, 160)
    if a["id"] == c["affiliate_id"]:
        return "No change."
    old = one(conn, "SELECT name FROM affiliates WHERE id = ?", c["affiliate_id"])
    conn.execute("UPDATE clients SET affiliate_id = ? WHERE id = ?", (a["id"], c["id"]))
    audit(conn, who_label(u), "Attribution changed", f"{c['name']}: {(old or {}).get('name', 'Unassigned')} → {a['name']} — {reason}")


@action("client.toggle")
def client_toggle(conn, u, d):
    c = must(conn, "clients", d.get("id"), "Client")
    new = "inactive" if c["status"] == "active" else "active"
    conn.execute("UPDATE clients SET status = ? WHERE id = ?", (new, c["id"]))
    audit(conn, who_label(u), "Client " + ("reactivated" if new == "active" else "marked inactive"), c["name"])


# ---------------------------------------------------------------- revenue
def is_locked(conn, client_id, month) -> bool:
    return bool(one(conn, """SELECT 1 FROM statements s JOIN clients c ON c.affiliate_id = s.affiliate_id
                             WHERE c.id = ? AND s.month = ?""", client_id, month))


def payment_values(conn, typ, ref, received, gst, ad, other, skip_id=None):
    """Check a payment's amounts and reference. Returns the signed (received, gst, ad, other, eligible)."""
    if received <= 0:
        raise ActionError("Amount received must be more than zero.")
    if min(gst, ad, other) < 0:
        raise ActionError("Deductions can't be negative.")
    eligible = r2(received - gst - ad - other)
    if eligible < 0:
        raise ActionError("GST, ad spend and pass-through exceed the amount received.")
    if one(conn, "SELECT 1 FROM payments WHERE lower(ref) = ? AND type = ? AND id <> ?", ref.lower(), typ, skip_id or ""):
        raise ActionError(f"Reference {ref} is already recorded — duplicates are blocked.")
    sign = -1 if typ == "refund" else 1
    return sign * received, sign * gst, sign * ad, sign * other, sign * eligible


def insert_payment(conn, client, typ, dt, ref, received, gst, ad, other, note):
    vals = payment_values(conn, typ, ref, received, gst, ad, other)
    conn.execute(
        """INSERT INTO payments(id, client_id, date, ref, type, received, gst, ad_spend, pass_through, eligible, note)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (new_id("p"), client["id"], dt, ref, typ, *vals, note),
    )
    return vals[-1]


@action("payment.add")
def payment_add(conn, u, d):
    c = must(conn, "clients", d.get("clientId"), "Client")
    typ = d.get("type") if d.get("type") in ("payment", "refund") else "payment"
    dt = valid_date(d.get("date"), "Date received")
    ref = s(d, "ref", "Reference", True, 40)
    elig = insert_payment(conn, c, typ, dt, ref, num(d, "received", "Amount"), num(d, "gst", "GST"),
                          num(d, "adSpend", "Ad spend"), num(d, "passThrough", "Pass-through"), s(d, "note", maxlen=120))
    audit(conn, who_label(u), "Refund recorded" if typ == "refund" else "Payment recorded", f"{c['name']} · {ref} · eligible {inr(elig)}")
    if is_locked(conn, c["id"], month_of(dt)):
        return "Saved. That month is already approved — add an adjustment to a later month."
    return "Payment saved."


@action("payment.import")
def payment_import(conn, u, d):
    text = str(d.get("csv") or "")
    ok, skipped = 0, []
    for row in csv.reader(io.StringIO(text)):
        f = [x.strip() for x in row]
        if len(f) < 4 or not f[0] or f[0].lower() == "client name":
            continue
        c = one(conn, "SELECT * FROM clients WHERE lower(name) = ?", f[0].lower())
        try:
            if not c:
                raise ActionError("unknown client")
            vals = [r2(float(x or 0)) for x in (f + ["0"] * 7)[3:7]]
            insert_payment(conn, c, "payment", valid_date(f[1]), f[2], *vals, "Imported")
            ok += 1
        except (ActionError, ValueError):
            skipped.append(f[0])
    if not ok:
        raise ActionError("Nothing imported. Check client names, dates (YYYY-MM-DD) and duplicate references.")
    audit(conn, who_label(u), "Payments imported", f"{ok} rows" + (f", {len(skipped)} skipped" if skipped else ""))
    return f"{ok} imported" + (f", {len(skipped)} skipped (unknown client, bad date or duplicate ref)" if skipped else ".")


@action("payment.update")
def payment_update(conn, u, d):
    p = must(conn, "payments", d.get("id"), "Payment")
    c = must(conn, "clients", d.get("clientId"), "Client")
    typ = d.get("type") if d.get("type") in ("payment", "refund") else "payment"
    dt = valid_date(d.get("date"), "Date received")
    ref = s(d, "ref", "Reference", True, 40)
    reason = s(d, "reason", "Reason for the change", True, 160)
    if is_locked(conn, p["client_id"], month_of(p["date"])):
        raise ActionError("That month is approved and locked. Record a refund or an adjustment instead.")
    if is_locked(conn, c["id"], month_of(dt)):
        raise ActionError(f"{month_of(dt)} is already approved for that client's affiliate — pick an open month.")
    vals = payment_values(conn, typ, ref, num(d, "received", "Amount"), num(d, "gst", "GST"),
                          num(d, "adSpend", "Ad spend"), num(d, "passThrough", "Pass-through"), skip_id=p["id"])
    conn.execute(
        """UPDATE payments SET client_id = ?, date = ?, ref = ?, type = ?, received = ?, gst = ?, ad_spend = ?,
           pass_through = ?, eligible = ?, note = ? WHERE id = ?""",
        (c["id"], dt, ref, typ, *vals, s(d, "note", maxlen=120), p["id"]),
    )
    old = one(conn, "SELECT name FROM clients WHERE id = ?", p["client_id"])
    audit(conn, who_label(u), "Payment edited",
          f"{old['name']} · {p['ref']} · {inr(p['eligible'])} → {c['name']} · {ref} · {inr(vals[-1])} — {reason}")
    return "Payment updated."


@action("payment.delete")
def payment_delete(conn, u, d):
    p = must(conn, "payments", d.get("id"), "Payment")
    reason = s(d, "reason", "Reason", True, 160)
    if is_locked(conn, p["client_id"], month_of(p["date"])):
        raise ActionError("That month is approved and locked. Record a refund or an adjustment instead.")
    c = one(conn, "SELECT name FROM clients WHERE id = ?", p["client_id"])
    conn.execute("DELETE FROM payments WHERE id = ?", (p["id"],))
    audit(conn, who_label(u), "Payment removed", f"{c['name']} · {p['ref']} · {inr(p['eligible'])} — {reason}")


# ---------------------------------------------------------------- commissions
def closed_unlocked(conn, aid, month):
    ledger = load_ledger(conn)
    if month >= ledger.cur:
        raise ActionError("This month is still open. Statements can be approved after it closes.")
    c = ledger.calc(aid, month)
    if c["locked"]:
        raise ActionError("This statement is already approved and locked.")
    return ledger, c


@action("statement.adjust")
def statement_adjust(conn, u, d):
    a = must(conn, "affiliates", d.get("affiliateId"), "Affiliate")
    month = s(d, "month", "Month", True)
    closed_unlocked(conn, a["id"], month)
    amount = num(d, "amount", "Amount")
    if not amount:
        raise ActionError("Adjustment amount can't be zero.")
    reason = s(d, "reason", "Reason", True, 160)
    conn.execute("INSERT INTO adjustments(affiliate_id, month, amount, reason, created_at, created_by) VALUES (?,?,?,?,?,?)",
                 (a["id"], month, amount, reason, now_iso(), who_label(u)))
    audit(conn, who_label(u), "Commission adjusted", f"{a['name']} · {month} · {inr(amount)} — {reason}")


@action("statement.approve")
def statement_approve(conn, u, d):
    a = must(conn, "affiliates", d.get("affiliateId"), "Affiliate")
    month = s(d, "month", "Month", True)
    ledger, c = closed_unlocked(conn, a["id"], month)
    approve_statement(conn, ledger, a["id"], month, who_label(u))
    audit(conn, who_label(u), "Statement approved", f"{a['name']} · {month} · {inr(c['final'])}")


@action("statement.approveAll")
def statement_approve_all(conn, u, d):
    month = s(d, "month", "Month", True)
    ledger = load_ledger(conn)
    if month >= ledger.cur:
        raise ActionError("This month is still open.")
    n = 0
    for a in fetch(conn, "SELECT id FROM affiliates"):
        if ledger.calc(a["id"], month)["status"] == "Pending approval":
            approve_statement(conn, ledger, a["id"], month, who_label(u))
            n += 1
    audit(conn, who_label(u), "Statements approved", f"{n} statements · {month}")
    return f"{n} statements approved."


@action("statement.reopen")
def statement_reopen(conn, u, d):
    st = one(conn, "SELECT * FROM statements WHERE affiliate_id = ? AND month = ?", d.get("affiliateId"), d.get("month"))
    if not st or st["status"] != "approved" or st["payout_id"]:
        raise ActionError("Only approved statements without a payout can be reopened.")
    conn.execute("DELETE FROM statements WHERE affiliate_id = ? AND month = ?", (st["affiliate_id"], st["month"]))
    name = one(conn, "SELECT name FROM affiliates WHERE id = ?", st["affiliate_id"])["name"]
    audit(conn, who_label(u), "Statement reopened", f"{name} · {st['month']}")


# ---------------------------------------------------------------- payouts
def affiliate_balance(conn, aid) -> dict:
    """Commission earned in every month so far (the current month as it stands), what has been
    paid or is being paid, and the difference still owed. Payments settle the oldest months first."""
    ledger = load_ledger(conn)
    finals = [(m, ledger.calc(aid, m)["final"]) for m in ledger.months()]
    earned = r2(sum(f for _, f in finals))
    settled = r2(sum(p["amount"] + p["tds"] for p in fetch(
        conn, "SELECT amount, tds FROM payouts WHERE affiliate_id = ? AND status IN ('processing','paid')", aid)))
    return {"earned": earned, "settled": settled, "due": r2(earned - settled), "finals": finals}


def settle_months(bal, amount) -> list:
    """Months (oldest first) that a payment of `amount` puts money towards, after earlier payments."""
    before, left, months = bal["settled"], amount, []
    for m, f in bal["finals"]:
        if f <= 0:
            continue
        open_part = f - min(before, f)
        before = max(0, before - f)
        if open_part <= 0.005:
            continue
        months.append(m)
        left -= open_part
        if left <= 0.005:
            break
    return months


@action("payout.create")
def payout_create(conn, u, d):
    """Record a payment of any amount (full or partial) against what the affiliate is owed."""
    a = must(conn, "affiliates", d.get("affiliateId"), "Affiliate")
    bal = affiliate_balance(conn, a["id"])
    gross = r2(num(d, "amount", "Amount"))
    if gross <= 0:
        raise ActionError("Enter an amount greater than zero.")
    if gross > bal["due"] + 0.005:
        raise ActionError(f"{inr(gross)} is more than the {inr(max(bal['due'], 0))} still owed to {a['name']}.")
    tds = num(d, "tds", "TDS")
    if tds < 0 or tds > gross:
        raise ActionError("TDS must be between zero and the payment amount.")
    status = d.get("status") if d.get("status") in ("processing", "paid") else "processing"
    ref = s(d, "ref", "Transaction reference", maxlen=40)
    if status == "paid" and not ref:
        raise ActionError("A transaction reference is required to mark a payout paid.")
    method = d.get("method") if d.get("method") in ("UPI", "Bank transfer") else a["payout_method"]
    # The months this payment settles (oldest unpaid first), shown as the payout period.
    months = settle_months(bal, gross)
    pid = new_id("po")
    conn.execute("INSERT INTO payouts(id, affiliate_id, periods, amount, tds, date, method, ref, status) VALUES (?,?,?,?,?,?,?,?,?)",
                 (pid, a["id"], json.dumps(months), r2(gross - tds), tds, valid_date(d.get("date"), "Payment date"), method, ref, status))
    audit(conn, who_label(u), "Payout created", f"{a['name']} · {inr(gross - tds)}" + (f" (TDS {inr(tds)})" if tds else "")
          + f" · {status}" + (f" · {ref}" if ref else ""))


@action("payout.paid")
def payout_paid(conn, u, d):
    p = must(conn, "payouts", d.get("id"), "Payout")
    if p["status"] != "processing":
        raise ActionError("Only processing payouts can be marked paid.")
    ref = s(d, "ref", "Transaction reference", True, 40)
    conn.execute("UPDATE payouts SET status = 'paid', ref = ?, date = ? WHERE id = ?", (ref, valid_date(d.get("date"), "Payment date"), p["id"]))
    conn.execute("UPDATE statements SET status = 'paid' WHERE payout_id = ?", (p["id"],))
    name = one(conn, "SELECT name FROM affiliates WHERE id = ?", p["affiliate_id"])["name"]
    audit(conn, who_label(u), "Payout paid", f"{name} · {inr(p['amount'])} · {ref}")


@action("payout.unpay")
def payout_unpay(conn, u, d):
    p = must(conn, "payouts", d.get("id"), "Payout")
    new = d.get("status")
    if (new, p["status"]) not in (("failed", "processing"), ("reversed", "paid")):
        raise ActionError("Processing payouts can fail; paid payouts can be reversed.")
    reason = s(d, "reason", "Reason", True, 160)
    conn.execute("UPDATE payouts SET status = ? WHERE id = ?", (new, p["id"]))
    conn.execute("UPDATE statements SET status = 'approved', payout_id = NULL WHERE payout_id = ?", (p["id"],))
    name = one(conn, "SELECT name FROM affiliates WHERE id = ?", p["affiliate_id"])["name"]
    audit(conn, who_label(u), f"Payout {new}", f"{name} · {inr(p['amount'])} — {reason}")


# ---------------------------------------------------------------- settings & data
@action("settings.save")
def settings_save(conn, u, d):
    old = get_settings(conn)
    tiers = []
    for i, t in enumerate(d.get("tiers") or []):
        last = i == len(old["tiers"]) - 1
        upto = None if last else num(t, "upto", f"Tier {i + 1} limit")
        rate = num(t, "rate", f"Tier {i + 1} rate")
        if not 0 <= rate <= 100:
            raise ActionError("Rates must be between 0 and 100.")
        if upto is not None and (upto <= 0 or (tiers and upto <= tiers[-1]["upto"])):
            raise ActionError("Tier limits must be positive and increase from tier to tier.")
        tiers.append({"upto": upto, "rate": rate})
    if len(tiers) != len(old["tiers"]):
        raise ActionError("Send every tier.")
    days, minimum = int(num(d, "payoutDays")), num(d, "minPayout")
    base = s(d, "baseUrl", "Referral link base", True, 200)
    if not (1 <= days <= 60) or minimum < 0 or not base.startswith(("https://", "http://")):
        raise ActionError("Check payout days (1-60), minimum payout and the link base (must start with https://).")
    set_setting(conn, "tiers", tiers)
    set_setting(conn, "payoutDays", days)
    set_setting(conn, "minPayout", minimum)
    set_setting(conn, "baseUrl", base)
    audit(conn, who_label(u), "Settings changed",
          f"Tiers {'/'.join(str(t['rate']) + '%' for t in old['tiers'])} → {'/'.join(str(t['rate']) + '%' for t in tiers)}; "
          f"payout {days} business days; minimum {inr(minimum)}")
    return "Settings saved. Approved statements keep the rate they were approved at."


@action("me.email")
def me_email(conn, u, d):
    """An admin changes their own sign-in email (confirmed with their current password)."""
    row = one(conn, "SELECT password_hash FROM users WHERE id = ?", u["id"])
    if not check_password_hash(row["password_hash"], str(d.get("current") or "")):
        raise ActionError("Current password is incorrect.")
    email = s(d, "email", "Email", True, 80).lower()
    if not EMAIL_RE.match(email):
        raise ActionError("Enter a valid email address.")
    if email == u["email"]:
        raise ActionError("That is already your sign-in email.")
    if one(conn, "SELECT id FROM users WHERE lower(email) = ?", email) or \
       one(conn, "SELECT id FROM affiliates WHERE lower(email) = ?", email):
        raise ActionError("Another account already uses that email.")
    conn.execute("UPDATE users SET email = ? WHERE id = ?", (email, u["id"]))
    audit(conn, who_label(u), "Sign-in email changed", f"{u['email']} → {email}")
    return f"Sign-in email changed to {email}. Use it next time you sign in."


@action("me.password")
def me_password(conn, u, d):
    row = one(conn, "SELECT password_hash FROM users WHERE id = ?", u["id"])
    if not check_password_hash(row["password_hash"], str(d.get("current") or "")):
        raise ActionError("Current password is incorrect.")
    pw = str(d.get("password") or "")
    if len(pw) < 8 or pw != d.get("confirm"):
        raise ActionError("New password must be at least 8 characters and match the confirmation.")
    conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(pw), u["id"]))
    audit(conn, who_label(u), "Password changed", u["email"])
    return "Password changed."


@action("data.sample")
def data_sample(conn, u, d):
    seed.load_sample(conn)
    return f"Sample data loaded. Sample affiliates sign in with password {seed.SAMPLE_PASSWORD}."


@action("data.wipe")
def data_wipe(conn, u, d):
    seed.wipe(conn)
    audit(conn, who_label(u), "All data cleared", "")
