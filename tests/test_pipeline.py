"""Unit tests for pipeline module using MockBackend."""

from datetime import date, timedelta

import pytest

from openclaw_crm.pipeline import (
    get_pipeline,
    create_deal,
    move_stage,
    get_pipeline_summary,
    get_stale_deals,
    STAGE_PROBABILITY,
    HEADERS,
)

# Index mapping for convenience
IDX = {header: i for i, header in enumerate(HEADERS)}


def make_row(**fields):
    """Create a data row with given header fields; unspecified fields are empty.
    Accepts both exact header names (e.g., 'Client', 'Stage') and snake_case with underscores
    (e.g., 'Last_Contact' maps to 'Last Contact', 'Referred_By' maps to 'Referred By').
    """
    row = [""] * len(HEADERS)
    for field, value in fields.items():
        # Try direct match first
        header_name = field
        if header_name not in IDX:
            # Convert underscores to spaces for headers with spaces (e.g., Last_Contact -> Last Contact)
            header_name = field.replace('_', ' ')
        if header_name in IDX:
            row[IDX[header_name]] = value
        else:
            raise KeyError(f"Field '{field}' not found in headers")
    return row


def test_get_pipeline_empty(mock_backend):
    assert get_pipeline(active_only=True) == []
    assert get_pipeline(active_only=False) == []


def test_get_pipeline_filters_active(mock_backend):
    lead_row = make_row(Client="LeadCo", Stage="lead")
    won_row = make_row(Client="WonCo", Stage="won")
    mock_backend.data.append(lead_row)
    mock_backend.data.append(won_row)
    active = get_pipeline(active_only=True)
    assert len(active) == 1
    assert active[0]["Client"] == "LeadCo"
    all_deals = get_pipeline(active_only=False)
    assert len(all_deals) == 2


def test_create_deal(mock_backend):
    initial_len = len(mock_backend.data)
    deal = {
        "client": "TestCo",
        "contact": "Test Contact",
        "source": "upwork",
        "stage": "Proposal",
        "budget": "$5,000",
        "rate_type": "hourly",
        "service": "Consulting",
        "first_contact": "2025-03-01",
        "last_contact": "2025-03-02",
        "next_action": "Call",
        "due_date": "2025-03-15",
        "notes": "Test note",
        "slack_channel": "#test",
        "proposal_link": "http://example.com",
        "owner": "Bob",
        "upwork_url": "http://upwork.com",
    }
    result = create_deal(deal)
    assert result["ok"] is True
    assert result["client"] == "TestCo"
    assert result["row"] == initial_len + 1
    row = mock_backend.data[-1]
    assert row[IDX["Client"]] == "TestCo"
    assert row[IDX["Contact"]] == "Test Contact"
    assert row[IDX["Source"]] == "upwork"
    assert row[IDX["Stage"]] == "proposal"
    assert row[IDX["Budget"]] == "$5,000"
    assert row[IDX["Rate Type"]] == "hourly"
    assert row[IDX["Service"]] == "Consulting"
    assert row[IDX["First Contact"]] == "2025-03-01"
    assert row[IDX["Last Contact"]] == "2025-03-02"
    assert row[IDX["Next Action"]] == "Call"
    assert row[IDX["Due Date"]] == "2025-03-15"
    assert row[IDX["Notes"]] == "Test note"
    assert row[IDX["Slack Channel"]] == "#test"
    assert row[IDX["Proposal Link"]] == "http://example.com"
    assert row[IDX["Owner"]] == "Bob"
    assert row[IDX["Upwork URL"]] == "http://upwork.com"
    # Probability formula
    prob = row[IDX["Probability"]]
    assert prob.startswith("=IFS(D")
    assert f"D{result['row']}" in prob
    # Empty referred by fields
    assert row[IDX["Referred By"]] == ""
    assert row[IDX["Network Parent"]] == ""
    assert row[IDX["Network Notes"]] == ""
    assert row[IDX["Signal Date"]] == ""


def test_create_deal_duplicate(mock_backend):
    deal = {"client": "DupCo", "stage": "lead"}
    result1 = create_deal(deal)
    result2 = create_deal(deal)
    assert result1["ok"] and result2["ok"]
    clients = [row[IDX["Client"]] for row in mock_backend.data[1:]]
    assert clients.count("DupCo") == 2


def test_create_deal_source_normalization(mock_backend):
    deal = {
        "client": "RefCo",
        "contact": "Jane",
        "stage": "lead",
        "referred_by": "Alice",
    }
    result = create_deal(deal)
    assert result["ok"]
    row = mock_backend.data[-1]
    assert row[IDX["Source"]] == "network"
    assert row[IDX["Stage"]] == "lead"
    assert row[IDX["Network Parent"]] == "Alice"
    assert row[IDX["Signal Date"]] == date.today().isoformat()
    assert row[IDX["Probability"]].startswith("=IFS(")


def test_move_stage_changes_stage_and_contact(mock_backend):
    row = make_row(Client="TestCo", Stage="lead", Last_Contact="2025-01-01")
    mock_backend.data.append(row)
    result = move_stage("TestCo", "proposal")
    assert result["ok"] is True
    assert result["client"] == "TestCo"
    assert result["stage"] == "proposal"
    updated_row = mock_backend.data[1]
    assert updated_row[IDX["Stage"]] == "proposal"
    assert updated_row[IDX["Last Contact"]] == date.today().isoformat()


def test_move_stage_case_insensitive(mock_backend):
    row = make_row(Client="TestCo", Stage="lead")
    mock_backend.data.append(row)
    result = move_stage("TESTCO", "PROPOSAL")
    assert result["ok"]
    assert mock_backend.data[1][IDX["Stage"]] == "proposal"


def test_move_stage_client_not_found(mock_backend):
    # Add an existing client to simulate non-empty pipeline
    row = make_row(Client="OtherCo", Stage="lead")
    mock_backend.data.append(row)
    result = move_stage("Nonexistent", "won")
    assert not result["ok"]
    assert "not found" in result["error"]


def test_move_stage_any_stage_allowed(mock_backend):
    row = make_row(Client="TestCo", Stage="lead")
    mock_backend.data.append(row)
    result = move_stage("TestCo", "BogusStage")
    assert result["ok"]
    assert mock_backend.data[1][IDX["Stage"]] == "bogusstage"


def test_get_pipeline_summary_empty(mock_backend):
    summary = get_pipeline_summary()
    assert summary["total_deals"] == 0
    assert summary["won_deals"] == 0
    assert summary["by_stage"] == {}
    assert summary["total_weighted_value"] == 0.0
    assert summary["stale_count"] == 0
    assert summary["network_count"] == 0
    assert summary["top_referrer"] == ""
    assert summary["deals"] == []


def test_get_pipeline_summary_with_data(mock_backend):
    today = date.today()
    recent = (today - timedelta(days=1)).isoformat()
    old = (today - timedelta(days=30)).isoformat()
    medium = (today - timedelta(days=10)).isoformat()  # stale but not as old

    rows = [
        make_row(Client="Co1", Stage="lead", Last_Contact=recent, Budget="$10,000", Owner="O1"),
        make_row(Client="Co2", Stage="qualifying", Last_Contact=old, Budget="$20,000", Owner="O2"),
        make_row(Client="Co3", Stage="proposal", Last_Contact=recent, Budget="$15,000", Referred_By="Alice", Owner="O3"),
        make_row(Client="Co4", Stage="negotiation", Last_Contact=medium, Budget="$25,000", Referred_By="Alice", Owner="O4"),
        make_row(Client="Co5", Stage="lead", Last_Contact=recent, Budget="$5,000", Referred_By="Bob", Owner="O5"),
        make_row(Client="Co6", Stage="won", Last_Contact=recent, Budget="$50,000", Owner="O6"),
        make_row(Client="Co7", Stage="lost", Last_Contact=old, Budget="$0", Owner="O7"),
    ]
    for r in rows:
        mock_backend.data.append(r)

    summary = get_pipeline_summary()

    # Active: all except won and lost -> 5
    assert summary["total_deals"] == 5
    assert summary["won_deals"] == 1
    assert summary["by_stage"] == {"lead": 2, "qualifying": 1, "proposal": 1, "negotiation": 1}
    expected_weighted = (
        10000 * STAGE_PROBABILITY["lead"] +
        20000 * STAGE_PROBABILITY["qualifying"] +
        15000 * STAGE_PROBABILITY["proposal"] +
        25000 * STAGE_PROBABILITY["negotiation"] +
        5000 * STAGE_PROBABILITY["lead"]
    )
    assert summary["total_weighted_value"] == round(expected_weighted, 2)
    # stale: active deals with Last Contact >=7 days: Co2 (30 days) and Co4 (10 days) -> 2
    assert summary["stale_count"] == 2
    # network: active deals with non-empty Referred By: Co3, Co4, Co5 -> 3
    assert summary["network_count"] == 3
    # top_referrer: Alice appears twice, Bob once -> Alice
    assert summary["top_referrer"] == "Alice"
    # deals list contains the 5 active deals
    assert len(summary["deals"]) == 5


def test_get_stale_deals_empty(mock_backend):
    buckets = get_stale_deals()  # default thresholds [7,14,21]
    assert set(buckets.keys()) == {7, 14, 21}
    assert all(len(lst) == 0 for lst in buckets.values())


def test_get_stale_deals_with_data(mock_backend):
    today = date.today()
    rows = [
        make_row(Client="Fresh1", Stage="lead", Last_Contact=today.isoformat()),
        make_row(Client="Stale7", Stage="lead", Last_Contact=(today - timedelta(days=7)).isoformat()),
        make_row(Client="Stale14", Stage="qualifying", Last_Contact=(today - timedelta(days=14)).isoformat()),
        make_row(Client="Stale21", Stage="proposal", Last_Contact=(today - timedelta(days=21)).isoformat()),
        make_row(Client="Stale30", Stage="negotiation", Last_Contact=(today - timedelta(days=30)).isoformat()),
    ]
    for r in rows:
        mock_backend.data.append(r)
    thresholds = [7, 14, 21]
    buckets = get_stale_deals(thresholds)
    assert set(buckets.keys()) == set(thresholds)
    # Bucket 21: >=21: Stale21 (21), Stale30 (30) -> 2
    assert len(buckets[21]) == 2
    clients_21 = {b["Client"] for b in buckets[21]}
    assert clients_21 == {"Stale21", "Stale30"}
    # Bucket 14: >=14 and <21: Stale14 (14) only
    assert len(buckets[14]) == 1
    assert buckets[14][0]["Client"] == "Stale14"
    # Bucket 7: >=7 and <14: Stale7 (7) only (Fresh1 not included)
    assert len(buckets[7]) == 1
    assert buckets[7][0]["Client"] == "Stale7"


def test_get_stale_deals_default_thresholds(mock_backend):
    today = date.today()
    rows = [
        make_row(Client="Fresh", Stage="lead", Last_Contact=today.isoformat()),
        make_row(Client="Stale10", Stage="lead", Last_Contact=(today - timedelta(days=10)).isoformat()),
        make_row(Client="Stale30", Stage="qualifying", Last_Contact=(today - timedelta(days=30)).isoformat()),
    ]
    for r in rows:
        mock_backend.data.append(r)
    buckets = get_stale_deals()  # defaults [7,14,21]
    assert set(buckets.keys()) == {7, 14, 21}
    # Fresh not in any bucket
    # Stale10 -> bucket 7
    assert any(b["Client"] == "Stale10" for b in buckets[7])
    # Stale30 -> bucket 21
    assert any(b["Client"] == "Stale30" for b in buckets[21])
    # Bucket 14 should be empty
    assert len(buckets[14]) == 0


def test_missing_columns(mock_backend):
    # Row with only Client provided (1 column) -> other fields missing
    short_row = ["PartialCo"]
    mock_backend.data.append(short_row)
    deals = get_pipeline(active_only=True)
    assert len(deals) == 1
    deal = deals[0]
    assert deal["Client"] == "PartialCo"
    # Stage should be empty because missing
    assert deal["Stage"] == ""
    # Other fields should be empty strings
    for key in ["Contact", "Source", "Budget", "Service", "Referred By", "Last Contact"]:
        assert deal.get(key) == ""
    # Summary should handle missing columns gracefully
    summary = get_pipeline_summary()
    # This deal is active (stage not won/lost), so total_deals=1
    assert summary["total_deals"] == 1
    # Budget missing -> weighted contribution 0
    assert summary["total_weighted_value"] == 0.0
    # Last Contact missing -> _days_since returns 999 -> stale_count=1
    assert summary["stale_count"] == 1
    # network_count 0
    assert summary["network_count"] == 0
