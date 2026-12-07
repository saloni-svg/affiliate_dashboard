"""Commission engine.

Policy (DigitalRyze affiliate program):
- Each calendar month, add up the eligible revenue received from every client attributed
  to the affiliate (eligible = received - GST - ad spend - pass-through; refunds negative).
- Find the ONE tier that total falls into and apply that rate to the WHOLE amount
  (flat rate, not progressive).
- Approved statements are snapshots: later data changes don't alter them; corrections
  go in as adjustments on a later month.

Everything here is pure Python so it can be unit-tested without Flask.
"""
from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

import timeutil


def r2(x) -> float:
    """Round money to paise, half-up (not Python's banker's rounding)."""
    return float(Decimal(str(x or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def month_of(d: str) -> str:
    return d[:7]


def add_month(m: str, k: int) -> str:
    y, mo = int(m[:4]), int(m[5:7]) + k
    while mo > 12:
        mo -= 12
        y += 1
    while mo < 1:
        mo += 12
        y -= 1
    return f"{y}-{mo:02d}"


def current_month(today: date | None = None) -> str:
    t = today or timeutil.today()
    return f"{t.year}-{t.month:02d}"


def tier_of(revenue: float, tiers: list) -> tuple[int, float]:
    """Return (tier index, rate %) for a month's total eligible revenue."""
    for i, t in enumerate(tiers):
        if t["upto"] is None or revenue <= t["upto"]:
            return i, t["rate"]
    return len(tiers) - 1, tiers[-1]["rate"]


def commission_for(revenue: float, tiers: list) -> dict:
    i, rate = tier_of(revenue, tiers)
    return {"revenue": r2(revenue), "tier": i, "rate": rate, "commission": r2(revenue * rate / 100)}


def business_days_after(month: str, n: int) -> str:
    """Date that is n business days (Mon-Fri) after the last day of `month`."""
    y, m = int(month[:4]), int(month[5:7])
    d = (date(y + (m == 12), (m % 12) + 1, 1)) - timedelta(days=1)
    k = 0
    while k < n:
        d += timedelta(days=1)
        if d.weekday() < 5:
            k += 1
    return d.isoformat()


class Ledger:
    """Builds every affiliate x month calculation from raw rows (dicts with camelCase keys)."""

    def __init__(self, settings, clients, payments, statements, adjustments, payouts, cur_month=None):
        self.tiers = settings["tiers"]
        self.cur = cur_month or current_month()
        self.client_aff = {c["id"]: c["affiliateId"] for c in clients if c.get("attribution", "approved") == "approved"}
        self.per = defaultdict(lambda: defaultdict(float))       # (aff, month) -> client -> eligible
        self.first_month = self.cur
        for p in payments:
            m = month_of(p["date"])
            self.first_month = min(self.first_month, m)
            aff = self.client_aff.get(p["clientId"])
            if aff:
                self.per[(aff, m)][p["clientId"]] += p["eligible"]
        self.statements = {(s["affiliateId"], s["month"]): s for s in statements}
        self.adjustments = defaultdict(list)
        for a in adjustments:
            self.adjustments[(a["affiliateId"], a["month"])].append(
                {"amount": a["amount"], "reason": a["reason"], "at": a["createdAt"]})
        self.payouts = {p["id"]: p for p in payouts}

    def months(self) -> list:
        out, m = [], self.first_month
        while m <= self.cur:
            out.append(m)
            m = add_month(m, 1)
        return out

    def closed_months(self) -> list:
        return [m for m in self.months() if m < self.cur]

    def calc(self, aff: str, m: str) -> dict:
        per = {k: r2(v) for k, v in self.per.get((aff, m), {}).items()}
        rev = r2(sum(per.values()))
        tier, rate = tier_of(rev, self.tiers)
        adjs = self.adjustments.get((aff, m), [])
        st = self.statements.get((aff, m))
        o = {
            "a": aff, "m": m, "rev": rev, "rate": rate, "tier": tier, "gross": r2(rev * rate / 100),
            "adj": r2(sum(x["amount"] for x in adjs)), "adjs": adjs, "per": per,
            "cur": m == self.cur, "locked": st is not None, "live": None, "drift": False,
            "st": ({"status": st["status"]} if st else ({"status": "draft"} if adjs else None)),
        }
        if st:  # approved snapshot wins
            o["live"] = rev
            o.update(rev=st["revenue"], rate=st["rate"], tier=st["tier"], gross=st["gross"], adj=st["adj"])
            o["drift"] = abs(rev - st["revenue"]) > 0.5
        o["final"] = r2(o["gross"] + o["adj"])
        if o["cur"]:
            o["status"] = "Provisional"
        elif st:
            o["status"] = "Paid" if st["status"] == "paid" else "Approved"
        else:
            o["status"] = "Pending approval" if (o["rev"] or o["adj"]) else "No revenue"
        payout = self.payouts.get(st["payoutId"]) if st and st.get("payoutId") else None
        o["payout"] = payout
        if st and st["status"] == "paid":
            o["payStatus"] = "Paid"
        elif payout:
            o["payStatus"] = payout["status"].capitalize()
        elif st:
            o["payStatus"] = "Awaiting payout"
        elif o["cur"]:
            o["payStatus"] = "Month open"
        elif o["status"] == "No revenue":
            o["payStatus"] = "—"
        else:
            o["payStatus"] = "Not approved"
        return o

    def all_calcs(self, affiliate_ids) -> dict:
        return {f"{a}|{m}": self.calc(a, m) for a in affiliate_ids for m in self.months()}
