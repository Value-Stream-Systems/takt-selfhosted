from datetime import datetime

from takt.analysis.accuracy import build_lead_rows, build_routing_rows, summarize


def test_lead_rows_flag_real_drift_only():
    rows = [
        # configured 7d, actual 21d, 10 receipts → flagged under
        ("ITEM-A", "Gasket", "7D", 10, 21.0, 14, 30, datetime(2026, 9, 1), "V001"),
        # within 3d noise band → skipped
        ("ITEM-B", "Foam", "14D", 8, 15.5, 10, 20, datetime(2026, 8, 1), "V002"),
        # too few receipts → skipped
        ("ITEM-C", "Film", "7D", 2, 40.0, 40, 40, datetime(2026, 7, 1), "V003"),
        # configured 30d, actual 12d → flagged over
        ("ITEM-D", "Tape", "30D", 5, 12.0, 8, 16, None, "V004"),
    ]
    out = build_lead_rows(rows)
    assert [r["item_no"] for r in out] == ["ITEM-D", "ITEM-A"]  # sorted by |delta|
    a = next(r for r in out if r["item_no"] == "ITEM-A")
    assert a["risk"] == "under" and a["delta_days"] == 14.0 and a["suggested_days"] == 21
    d = next(r for r in out if r["item_no"] == "ITEM-D")
    assert d["risk"] == "over" and d["last_receipt"] is None


def test_routing_rows_flag_out_of_band_ratios():
    rows = [
        # actual 2x standard over 5 ops → flagged increase
        ("PACKAGING", "ITEM-A", 5, 100.0, 900.0, 1000.0, 10.0, 500.0),
        # ratio 1.0 → skipped
        ("SLITTING", "ITEM-B", 6, 50.0, 450.0, 2000.0, 0.0, 500.0),
        # too few ops → skipped
        ("PPAP", "ITEM-C", 2, 10.0, 90.0, 100.0, 0.0, 20.0),
        # actual half of standard → flagged decrease
        ("ROTARY", "ITEM-D", 4, 20.0, 230.0, 800.0, 0.0, 500.0),
    ]
    out = build_routing_rows(rows)
    assert {r["work_center"] for r in out} == {"PACKAGING", "ROTARY"}
    pk = next(r for r in out if r["work_center"] == "PACKAGING")
    assert pk["ratio"] == 2.0 and "increase" in pk["suggestion"]
    rt = next(r for r in out if r["work_center"] == "ROTARY")
    assert rt["ratio"] == 0.5 and "decrease" in rt["suggestion"]


def test_summary_counts():
    lead = build_lead_rows([("I1", "", "7D", 5, 20.0, 15, 25, None, "V")])
    routing = build_routing_rows([("WC", "I1", 5, 0.0, 1000.0, 100.0, 0.0, 500.0)])
    s = summarize(lead, routing)
    assert s["lead_items_flagged"] == 1 and s["lead_items_under"] == 1
    assert s["routing_flagged"] == 1 and s["routing_understated"] == 1
    assert s["routing_extra_hours"] == round(500.0 / 60.0, 1)
