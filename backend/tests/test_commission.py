"""Unit tests for the commission engine (no Flask needed)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from commission import Ledger, business_days_after, commission_for, r2, tier_of  # noqa: E402
from db import DEFAULT_SETTINGS  # noqa: E402

TIERS = DEFAULT_SETTINGS["tiers"]


def test_tier_boundaries_are_inclusive_upper_limits():
    assert tier_of(0, TIERS) == (0, 10)
    assert tier_of(100000, TIERS) == (0, 10)
    assert tier_of(100000.01, TIERS) == (1, 12.5)
    assert tier_of(300000, TIERS) == (1, 12.5)
    assert tier_of(500000, TIERS) == (2, 15)
    assert tier_of(1000000, TIERS) == (3, 17.5)
    assert tier_of(1000001, TIERS) == (4, 20)


def test_flat_rate_applies_to_whole_month():
    # The policy example: ₹4,00,000 → 15% on everything = ₹60,000 (not progressive).
    assert commission_for(400000, TIERS)["commission"] == 60000
    assert commission_for(120000, TIERS)["commission"] == 15000
    assert commission_for(1200000, TIERS)["commission"] == 240000


def test_rounding_is_half_up_to_paise():
    assert r2(0.125) == 0.13
    assert r2(2.675) == 2.68


def make_ledger(payments, statements=(), adjustments=(), cur="2026-12"):
    clients = [{"id": "c1", "affiliateId": "a1", "attribution": "approved"},
               {"id": "c2", "affiliateId": "a1", "attribution": "approved"},
               {"id": "c3", "affiliateId": "a2", "attribution": "approved"}]
    return Ledger(DEFAULT_SETTINGS, clients, payments, list(statements), list(adjustments), [], cur)


def pay(cid, d, eligible):
    return {"clientId": cid, "date": d, "eligible": eligible}


def test_revenue_from_all_clients_is_combined_for_the_tier():
    led = make_ledger([pay("c1", "2026-11-05", 250000), pay("c2", "2026-11-20", 150000), pay("c3", "2026-11-03", 900000)])
    c = led.calc("a1", "2026-11")
    assert c["rev"] == 400000 and c["rate"] == 15 and c["final"] == 60000
    assert c["per"] == {"c1": 250000, "c2": 150000}
    assert c["status"] == "Pending approval"
    assert led.calc("a2", "2026-11")["rate"] == 17.5      # other affiliate is separate


def test_refund_reduces_the_month_and_can_drop_the_tier():
    led = make_ledger([pay("c1", "2026-11-05", 310000), pay("c1", "2026-11-25", -20000)])
    c = led.calc("a1", "2026-11")
    assert c["rev"] == 290000 and c["rate"] == 12.5 and c["final"] == 36250


def test_current_month_is_provisional():
    led = make_ledger([pay("c1", "2026-12-03", 50000)])
    assert led.calc("a1", "2026-12")["status"] == "Provisional"


def test_approved_snapshot_is_not_changed_by_later_payments():
    st = {"affiliateId": "a1", "month": "2026-10", "status": "approved", "revenue": 200000, "rate": 12.5, "tier": 1,
          "gross": 25000, "adj": 0, "final": 25000, "payoutId": None}
    led = make_ledger([pay("c1", "2026-10-05", 200000), pay("c2", "2026-10-30", 150000)], statements=[st])
    c = led.calc("a1", "2026-10")
    assert c["final"] == 25000 and c["rate"] == 12.5 and c["locked"]
    assert c["drift"] and c["live"] == 350000
    assert c["payStatus"] == "Awaiting payout"


def test_adjustments_add_to_final():
    adj = {"affiliateId": "a1", "month": "2026-11", "amount": -1200, "reason": "credit note", "createdAt": "x"}
    led = make_ledger([pay("c1", "2026-11-05", 100000)], adjustments=[adj])
    c = led.calc("a1", "2026-11")
    assert c["gross"] == 10000 and c["adj"] == -1200 and c["final"] == 8800


def test_business_days_skip_weekends():
    # Nov 2026 ends on Monday 30th; 15 business days later is Monday 21 Dec.
    assert business_days_after("2026-11", 15) == "2026-12-21"
