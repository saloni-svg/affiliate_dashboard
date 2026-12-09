"""End-to-end API tests: logins, permissions, data isolation and the monthly workflow."""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402
from seed import SAMPLE_PASSWORD  # noqa: E402

ADMIN = ("admin@test.local", "Admin@12345")


# Tests use a fresh SQLite file by default. To run them against Postgres instead, set
# TEST_DATABASE_URL to an EMPTY throwaway database (every test drops and recreates its tables).
TEST_PG = os.environ.get("TEST_DATABASE_URL")


def fresh_database(tmp_path):
    if not TEST_PG:
        return str(tmp_path / "test.db")
    import psycopg
    with psycopg.connect(TEST_PG, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    return TEST_PG


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": fresh_database(tmp_path), "ADMIN_EMAIL": ADMIN[0], "ADMIN_PASSWORD": ADMIN[1],
                       "LOAD_SAMPLE_ON_FIRST_RUN": True, "TESTING": True})


def post_login(c, page, email, password):
    token = re.search(r'name="csrf" value="([^"]+)"', c.get(page).get_data(as_text=True)).group(1)
    return c.post(page, data={"email": email, "password": password, "csrf": token})


def login(app, email, password):
    """Sign in on the right page: the team at /admin/login, partners at /login."""
    c = app.test_client()
    page = "/admin/login" if email == ADMIN[0] else "/login"
    r = post_login(c, page, email, password)
    assert r.status_code == 302, "login failed"
    c.csrf = re.search(r'name="csrf" content="([^"]+)"', c.get("/admin" if email == ADMIN[0] else "/", follow_redirects=True).get_data(as_text=True)).group(1)
    return c


def act(c, name, body=None):
    return c.post(f"/api/action/{name}", json=body or {}, headers={"X-CSRF-Token": c.csrf})


def test_login_required(app):
    c = app.test_client()
    assert c.get("/").status_code == 302
    assert c.get("/api/state").status_code == 401


def test_wrong_password_rejected(app):
    c = app.test_client()
    r = post_login(c, "/admin/login", ADMIN[0], "nope")
    assert r.status_code == 200 and "incorrect" in r.get_data(as_text=True)


def test_each_sign_in_page_accepts_only_its_own_accounts(app):
    c = app.test_client()
    r = post_login(c, "/login", ADMIN[0], ADMIN[1])
    assert r.status_code == 200 and "/admin/login" in r.get_data(as_text=True)
    assert c.get("/api/state").status_code == 401            # not signed in
    r = post_login(c, "/admin/login", "rohan.mehta@example.com", SAMPLE_PASSWORD)
    assert r.status_code == 200 and "Partners sign in at the main page" in r.get_data(as_text=True)
    assert c.get("/api/state").status_code == 401


def test_admin_can_change_sign_in_email(app):
    c = login(app, ADMIN[0], ADMIN[1])
    assert act(c, "me.email", {"email": "new@test.local", "current": "wrong"}).status_code == 400
    assert act(c, "me.email", {"email": "rohan.mehta@example.com", "current": ADMIN[1]}).status_code == 400  # taken
    assert act(c, "me.email", {"email": "New@Test.local", "current": ADMIN[1]}).get_json()["ok"]
    c2 = app.test_client()
    r = post_login(c2, "/admin/login", "new@test.local", ADMIN[1])
    assert r.status_code == 302 and r.headers["Location"] == "/admin"
    assert post_login(app.test_client(), "/admin/login", ADMIN[0], ADMIN[1]).status_code == 200   # old email no longer works


def test_admin_and_partner_can_be_signed_in_together(app):
    """Signing in as a partner in another tab must not turn the admin dashboard into the partner one."""
    c = login(app, ADMIN[0], ADMIN[1])
    r = post_login(c, "/login", "rohan.mehta@example.com", SAMPLE_PASSWORD)
    assert r.headers["Location"] == "/"
    assert c.get("/admin").status_code == 200
    assert c.get("/").status_code == 200
    assert c.get("/api/state", headers={"X-Portal": "admin"}).get_json()["me"]["role"] == "admin"
    assert c.get("/api/state", headers={"X-Portal": "affiliate"}).get_json()["me"]["role"] == "affiliate"
    # Signing out of the partner portal keeps the admin signed in.
    assert c.post("/logout", data={"csrf": c.csrf, "portal": "affiliate"}).headers["Location"] == "/login"
    assert c.get("/admin").status_code == 200
    assert c.get("/").status_code == 302


def test_partner_and_admin_addresses_are_separate(app):
    anon = app.test_client()
    assert anon.get("/").headers["Location"].startswith("/login")
    assert anon.get("/partner").headers["Location"] == "/"                 # old addresses still work
    assert anon.get("/partner/login").headers["Location"] == "/login"
    assert anon.get("/admin").headers["Location"].startswith("/admin/login")
    assert "Apply to the affiliate program" not in anon.get("/login").get_data(as_text=True)
    assert "Apply to the affiliate program" not in anon.get("/admin/login").get_data(as_text=True)

    aff = login(app, "rohan.mehta@example.com", SAMPLE_PASSWORD)
    assert aff.get("/admin").headers["Location"].startswith("/admin/login")   # partners can't open the admin console
    page = aff.get("/").get_data(as_text=True)
    assert "Partner Portal" in page and 'id="roleSel"' not in page
    assert aff.post("/logout", data={"csrf": aff.csrf, "portal": "affiliate"}).headers["Location"] == "/login"

    adm = login(app, ADMIN[0], ADMIN[1])
    assert adm.get("/").headers["Location"].startswith("/login")
    assert 'id="roleSel"' in adm.get("/admin").get_data(as_text=True)
    assert adm.post("/logout", data={"csrf": adm.csrf}).headers["Location"] == "/admin/login"


def test_affiliate_sees_only_own_data(app):
    c = login(app, "rohan.mehta@example.com", SAMPLE_PASSWORD)
    s = c.get("/api/state").get_json()
    assert s["me"]["role"] == "affiliate"
    assert [a["id"] for a in s["affiliates"]] == ["a1"]
    assert {cl["affiliateId"] for cl in s["clients"]} == {"a1"}
    assert s["payments"] == [] and s["audit"] == []
    assert all(k.startswith("a1|") for k in s["calcs"])
    assert "note" not in s["affiliates"][0]


def test_affiliate_cannot_run_admin_actions(app):
    c = login(app, "rohan.mehta@example.com", SAMPLE_PASSWORD)
    r = act(c, "statement.approve", {"affiliateId": "a1", "month": "2026-01"})
    assert r.status_code == 403
    r = act(c, "affiliate.save", {"id": "a2", "name": "x", "email": "x@y.z", "code": "HACK"})
    assert r.status_code == 403


def test_affiliate_cannot_edit_someone_else(app):
    c = login(app, "rohan.mehta@example.com", SAMPLE_PASSWORD)
    r = act(c, "account.update", {"affiliateId": "a2", "name": "Rohan M", "email": "rohan.mehta@example.com"})
    assert r.status_code == 200
    s = r.get_json()["state"]
    assert s["affiliates"][0]["id"] == "a1" and s["affiliates"][0]["name"] == "Rohan M"


def test_csrf_required(app):
    c = login(app, ADMIN[0], ADMIN[1])
    r = c.post("/api/action/client.toggle", json={"id": "c1"})
    assert r.status_code == 403


def test_admin_add_edit_affiliate_and_new_login_works(app):
    c = login(app, ADMIN[0], ADMIN[1])
    r = act(c, "affiliate.save", {"name": "Neha Shah", "email": "neha@example.com", "code": "neha10", "status": "active",
                                  "joined": "2026-12-01", "password": "Welcome@123", "pan": "ABCDE1234F"})
    assert r.get_json()["ok"], r.get_json()
    a = next(x for x in r.get_json()["state"]["affiliates"] if x["email"] == "neha@example.com")
    assert a["code"] == "NEHA10"
    r = act(c, "affiliate.save", {**a, "phone": "99999 00000", "acct": ""})
    assert r.get_json()["ok"]
    assert "phone" in r.get_json()["state"]["audit"][0]["detail"]
    # duplicate code blocked
    r = act(c, "affiliate.save", {**a, "code": "AFF1024"})
    assert r.status_code == 400 and "already in use" in r.get_json()["error"]
    # bad PAN blocked
    r = act(c, "affiliate.save", {**a, "pan": "BAD"})
    assert r.status_code == 400
    login(app, "neha@example.com", "Welcome@123")


def test_monthly_workflow_payment_approve_payout(app):
    c = login(app, ADMIN[0], ADMIN[1])
    s = c.get("/api/state").get_json()
    last = s["months"][-2]
    pending = [k for k, v in s["calcs"].items() if k.endswith("|" + last) and v["status"] == "Pending approval"]
    assert pending
    # duplicate payment reference blocked
    r = act(c, "payment.add", {"clientId": "c1", "type": "payment", "date": last + "-20", "ref": "DRZ-INV-2601",
                               "received": 1000, "gst": 0})
    assert r.status_code == 400
    # adjust, approve all, pay
    r = act(c, "statement.adjust", {"affiliateId": "a2", "month": last, "amount": 500, "reason": "bonus"})
    assert r.get_json()["ok"]
    r = act(c, "statement.approveAll", {"month": last})
    s = r.get_json()["state"]
    assert s["calcs"]["a2|" + last]["status"] == "Approved"
    assert s["calcs"]["a2|" + last]["adj"] == 500
    # approved month is locked
    r = act(c, "statement.adjust", {"affiliateId": "a2", "month": last, "amount": 1, "reason": "x"})
    assert r.status_code == 400
    # any amount can be paid, up to what is owed (all months so far, current month included)
    owed = sum(v["final"] for k, v in s["calcs"].items() if k.startswith("a2|"))
    owed -= sum(p["amount"] + p["tds"] for p in s["payouts"] if p["affiliateId"] == "a2" and p["status"] in ("processing", "paid"))
    r = act(c, "payout.create", {"affiliateId": "a2", "amount": round(owed, 2) + 1, "date": "2026-12-15", "ref": "UTR0", "status": "paid"})
    assert r.status_code == 400                      # more than owed
    r = act(c, "payout.create", {"affiliateId": "a2", "amount": 500, "date": "2026-12-15", "method": "UPI", "ref": "UTR1", "status": "paid", "tds": 0})
    assert r.get_json()["ok"], r.get_json()
    s = r.get_json()["state"]
    po = [p for p in s["payouts"] if p["ref"] == "UTR1"][0]
    assert po["amount"] == 500 and po["periods"]       # partial payment, tied to the oldest unpaid month(s)
    r = act(c, "payout.create", {"affiliateId": "a2", "amount": round(owed - 500, 2), "date": "2026-12-16", "ref": "UTR2", "status": "paid"})
    assert r.get_json()["ok"], r.get_json()           # the rest can be paid too
    r = act(c, "payout.create", {"affiliateId": "a2", "amount": 1, "date": "2026-12-16", "ref": "UTR3", "status": "paid"})
    assert r.status_code == 400                       # nothing left owed
    # the open month can't be approved
    r = act(c, "statement.approve", {"affiliateId": "a1", "month": s["curMonth"]})
    assert r.status_code == 400


def test_no_public_sign_up(app):
    """Only admins create partner accounts: the old apply address just goes to sign-in."""
    c = app.test_client()
    assert "/apply" not in c.get("/login").get_data(as_text=True)
    assert c.get("/apply").headers["Location"] == "/login"
    assert c.post("/apply", data={"name": "New Person", "email": "new@example.com", "password": "Secret@123"}).status_code == 302
    assert post_login(app.test_client(), "/login", "new@example.com", "Secret@123").status_code == 200   # no account made


# ---------------------------------------------------------------- forgot / reset password
PARTNER = "rohan.mehta@example.com"


def form_post(c, page, data):
    token = re.search(r'name="csrf" value="([^"]+)"', c.get(page).get_data(as_text=True)).group(1)
    return c.post(page, data={**data, "csrf": token})


def admin_reset_link(app, email=PARTNER):
    c = login(app, ADMIN[0], ADMIN[1])
    aid = next(a["id"] for a in c.get("/api/state").get_json()["affiliates"] if a["email"] == email)
    j = act(c, "affiliate.resetLink", {"id": aid}).get_json()
    assert j["ok"] and j["link"]
    return j["link"].split("://", 1)[1].split("/", 1)[1]          # path part: reset-password/<token>


def test_partner_sign_in_page_links_to_forgot_password(app):
    c = app.test_client()
    assert "/forgot-password" in c.get("/login").get_data(as_text=True)
    assert "/admin/forgot-password" in c.get("/admin/login").get_data(as_text=True)


def test_forgot_password_request_reaches_admin_without_revealing_accounts(app):
    c = app.test_client()
    known = form_post(c, "/forgot-password", {"email": PARTNER})
    unknown = form_post(c, "/forgot-password", {"email": "nobody@example.com"})
    assert known.status_code == unknown.status_code == 302                     # same answer either way
    adm = login(app, ADMIN[0], ADMIN[1])
    st = adm.get("/api/state").get_json()
    rohan = next(a for a in st["affiliates"] if a["email"] == PARTNER)
    assert [r["affiliateId"] for r in st["resetRequests"]] == [rohan["id"]]
    act(adm, "affiliate.resetLink", {"id": rohan["id"]})                        # admin answers it
    assert adm.get("/api/state").get_json()["resetRequests"] == []
    for _ in range(5):                                                         # rate limit: 3 an hour
        form_post(c, "/forgot-password", {"email": PARTNER})
    assert len(adm.get("/api/state").get_json()["resetRequests"]) == 1


def test_reset_link_sets_new_password_once(app):
    path = admin_reset_link(app)
    c = app.test_client()
    assert "Choose a new password" in c.get("/" + path).get_data(as_text=True)
    r = form_post(c, "/" + path, {"password": "short", "confirm": "short"})
    assert r.status_code == 200 and "at least 8" in r.get_data(as_text=True)
    r = form_post(c, "/" + path, {"password": "Brand#New99", "confirm": "Other#New99"})
    assert "match" in r.get_data(as_text=True)
    r = form_post(c, "/" + path, {"password": "Brand#New99", "confirm": "Brand#New99"})
    assert r.status_code == 302 and r.headers["Location"] == "/login"
    assert post_login(app.test_client(), "/login", PARTNER, "Brand#New99").status_code == 302       # new works
    assert post_login(app.test_client(), "/login", PARTNER, SAMPLE_PASSWORD).status_code == 200     # old doesn't
    assert app.test_client().get("/" + path).status_code == 404                                     # link used up


def test_saving_a_new_password_cancels_other_reset_links(app):
    first, second = admin_reset_link(app), admin_reset_link(app)
    c = app.test_client()
    assert form_post(c, "/" + second, {"password": "Brand#New99", "confirm": "Brand#New99"}).status_code == 302
    assert app.test_client().get("/" + first).status_code == 404
    assert app.test_client().get("/reset-password/not-a-real-token").status_code == 404


def test_partner_changing_password_in_account_works_for_next_sign_in(app):
    c = login(app, PARTNER, SAMPLE_PASSWORD)
    me = c.get("/api/state").get_json()["affiliates"][0]
    assert act(c, "account.update", {**me, "password": "Changed#123", "confirm": "Changed#123"}).get_json()["ok"]
    assert post_login(app.test_client(), "/login", PARTNER, "Changed#123").status_code == 302
    assert post_login(app.test_client(), "/login", PARTNER, SAMPLE_PASSWORD).status_code == 200


def add_second_admin(app, email="second@test.local", pw="Second@12345"):
    import seed
    from db import get_db
    with app.app_context():
        seed.create_admin(get_db(), email, pw)
        get_db().commit()
    return email, pw


def test_admin_forgot_password_reaches_other_admins_and_reset_works(app):
    email, _ = add_second_admin(app)
    c = app.test_client()
    assert form_post(c, "/admin/forgot-password", {"email": email}).headers["Location"] == "/admin/login"
    form_post(c, "/forgot-password", {"email": email})              # partner form ignores admin accounts
    adm = login(app, ADMIN[0], ADMIN[1])
    reqs = adm.get("/api/state").get_json()["resetRequests"]
    assert [(r["role"], r["email"]) for r in reqs] == [("admin", email)]
    j = act(adm, "admin.resetLink", {"userId": reqs[0]["userId"]}).get_json()
    path = j["link"].split("://", 1)[1].split("/", 1)[1]
    assert path.startswith("admin/reset-password/")
    assert app.test_client().get("/" + path.replace("admin/", "", 1)).status_code == 404   # not on the partner page
    r = form_post(app.test_client(), "/" + path, {"password": "Admin#New99", "confirm": "Admin#New99"})
    assert r.status_code == 302 and r.headers["Location"] == "/admin/login"
    assert post_login(app.test_client(), "/admin/login", email, "Admin#New99").status_code == 302
    assert app.test_client().get("/" + path).status_code == 404


def test_admin_cannot_make_reset_link_for_self_and_partners_cannot_at_all(app):
    adm = login(app, ADMIN[0], ADMIN[1])
    form_post(app.test_client(), "/admin/forgot-password", {"email": ADMIN[0]})
    assert adm.get("/api/state").get_json()["resetRequests"] == []          # own request isn't shown to self
    from db import get_db
    with app.app_context():
        me = get_db().execute("SELECT id FROM users WHERE email = ?", (ADMIN[0],)).fetchone()["id"]
    assert act(adm, "admin.resetLink", {"userId": me}).status_code == 400
    p = login(app, PARTNER, SAMPLE_PASSWORD)
    assert act(p, "admin.resetLink", {"userId": me}).status_code == 403
    assert act(p, "affiliate.resetLink", {"id": "a1"}).status_code == 403


def test_payment_edit(app):
    c = login(app, ADMIN[0], ADMIN[1])
    s = c.get("/api/state").get_json()
    cur = s["curMonth"]
    r = act(c, "payment.add", {"clientId": "c1", "type": "payment", "date": cur + "-02", "ref": "EDIT-1",
                               "received": 11800, "gst": 1800})
    p = [x for x in r.get_json()["state"]["payments"] if x["ref"] == "EDIT-1"][0]
    body = {"id": p["id"], "clientId": "c1", "type": "payment", "date": cur + "-03", "ref": "EDIT-2",
            "received": 23600, "gst": 3600, "adSpend": 0, "passThrough": 0, "note": "fixed"}
    assert act(c, "payment.update", body).status_code == 400              # reason required
    r = act(c, "payment.update", {**body, "reason": "wrong amount"})
    assert r.get_json()["ok"], r.get_json()
    s = r.get_json()["state"]
    p2 = [x for x in s["payments"] if x["id"] == p["id"]][0]
    assert (p2["ref"], p2["date"], p2["eligible"], p2["note"]) == ("EDIT-2", cur + "-03", 20000, "fixed")
    assert s["audit"][0]["action"] == "Payment edited"
    # can't take another payment's reference
    r = act(c, "payment.update", {**body, "ref": "DRZ-INV-2601", "reason": "x"})
    assert r.status_code == 400 and "already recorded" in r.get_json()["error"]
    # can't edit a payment in an approved month
    last = s["months"][-2]
    act(c, "statement.approveAll", {"month": last})
    s = c.get("/api/state").get_json()
    old = [x for x in s["payments"] if x["date"].startswith(last) and x["clientId"] == "c1"][0]
    r = act(c, "payment.update", {**body, "id": old["id"], "ref": old["ref"], "date": old["date"], "reason": "x"})
    assert r.status_code == 400 and "locked" in r.get_json()["error"]
