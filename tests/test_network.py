"""Unit tests for network module using a multi-sheet mock backend."""

import os
import pytest
from datetime import date

from openclaw_crm.sheets import SheetsBackend, SheetResult, set_backend
from openclaw_crm.config import clear_config_cache
from openclaw_crm.pipeline import HEADERS as PIPELINE_HEADERS, create_deal
from openclaw_crm.network import (
    add_signal,
    promote_signal,
    dismiss_signal,
    get_network_tree,
    get_network_value,
    check_competitor_guard,
    SIGNAL_HEADERS,
)

# Import the single-sheet MockBackend from conftest as base
from tests.conftest import MockBackend as SingleSheetMockBackend


class MultiSheetMockBackend(SingleSheetMockBackend):
    """In-memory mock backend that simulates multiple sheets/ranges.

    Uses the base MockBackend from conftest but overrides to store separate sheets.
    """

    def __init__(self):
        # Don't initialize single-sheet data; use our own sheet dict.
        self.sheets: dict[str, list[list[str]]] = {}
        self.fail_append_on: str | None = None
        self.fail_update_on: str | None = None

    def _get_sheet_name(self, range_: str) -> str:
        """Extract sheet name from a range string like 'Sheet!A:Z' or ''Sheet Name'!A:F'."""
        if '!' in range_:
            sheet_part = range_.split('!', 1)[0]
        else:
            sheet_part = range_
        sheet_name = sheet_part.strip(" '\"")
        return sheet_name

    def read(self, spreadsheet_id: str, range_: str) -> SheetResult:
        sheet = self._get_sheet_name(range_)
        if sheet not in self.sheets:
            return SheetResult(success=True, data={"values": []})
        rows = [row[:] for row in self.sheets[sheet]]
        return SheetResult(success=True, data={"values": rows})

    def append(self, spreadsheet_id: str, range_: str, values: list[list[str]]) -> SheetResult:
        sheet = self._get_sheet_name(range_)
        if self.fail_append_on == sheet:
            return SheetResult(success=False, data=None, error="Simulated append failure")
        if sheet not in self.sheets:
            self.sheets[sheet] = []
        for row in values:
            self.sheets[sheet].append(row[:])
        return SheetResult(success=True, data=None)

    def update(self, spreadsheet_id: str, range_: str, values: list[list[str]]) -> SheetResult:
        if not values:
            return SheetResult(success=False, data=None, error="No rows provided")
        sheet = self._get_sheet_name(range_)
        if self.fail_update_on == sheet:
            return SheetResult(success=False, data=None, error="Simulated update failure")
        if sheet not in self.sheets:
            return SheetResult(success=False, data=None, error=f"Sheet '{sheet}' not found")
        try:
            if '!' in range_:
                cell_part = range_.split('!', 1)[1].split(':', 1)[0]
            else:
                cell_part = range_
            row_str = "".join(filter(str.isdigit, cell_part))
            row_num = int(row_str) if row_str else 1
        except Exception as e:
            return SheetResult(success=False, data=None, error=f"Invalid range: {e}")
        if row_num < 1 or row_num > len(self.sheets[sheet]):
            return SheetResult(success=False, data=None, error=f"Row {row_num} out of range (1-{len(self.sheets[sheet])})")
        self.sheets[sheet][row_num - 1] = values[0][:]
        return SheetResult(success=True, data=None)


@pytest.fixture
def network_backend():
    """Setup a fresh MultiSheetMockBackend with required sheets for network tests."""
    os.environ["CRM_SPREADSHEET_ID"] = "test_spreadsheet"
    clear_config_cache()
    backend = MultiSheetMockBackend()
    # Initialize sheets with headers
    backend.sheets['Pipeline'] = [PIPELINE_HEADERS.copy()]
    backend.sheets['Network Signals'] = [SIGNAL_HEADERS.copy()]
    # Clients sheet: at least Client and Status columns
    backend.sheets['Clients'] = [["Client", "Status"]]
    set_backend(backend)
    yield backend
    # Cleanup
    set_backend(None)
    if "CRM_SPREADSHEET_ID" in os.environ:
        del os.environ["CRM_SPREADSHEET_ID"]


# Tests for add_signal
def test_add_signal(network_backend):
    assert len(network_backend.sheets['Network Signals']) == 1  # header only
    signal = {
        "source_client": "Alice",
        "channel": "linkedin",
        "signal_text": "Great company",
        "mentioned_company": "Acme Corp",
    }
    res = add_signal(signal)
    assert res["ok"] is True
    assert res["status"] == "new"
    assert len(network_backend.sheets['Network Signals']) == 2
    row = network_backend.sheets['Network Signals'][1]
    assert row[0]  # timestamp non-empty
    assert row[1] == "Alice"
    assert row[2] == "linkedin"
    assert row[3] == "Great company"
    assert row[4] == "Acme Corp"
    assert row[5] == "new"


def test_add_signal_with_timestamp(network_backend):
    ts = "2025-03-08T12:00:00"
    signal = {
        "source_client": "Bob",
        "channel": "email",
        "signal_text": "Referral",
        "mentioned_company": "Beta Inc",
        "timestamp": ts,
    }
    res = add_signal(signal)
    assert res["ok"]
    row = network_backend.sheets['Network Signals'][1]
    assert row[0] == ts
    assert row[5] == "new"


def test_add_signal_multiple(network_backend):
    add_signal({"source_client": "A", "channel": "c1", "signal_text": "t1", "mentioned_company": "M1"})
    add_signal({"source_client": "B", "channel": "c2", "signal_text": "t2", "mentioned_company": "M2"})
    assert len(network_backend.sheets['Network Signals']) == 3  # header + 2
    assert network_backend.sheets['Network Signals'][1][1] == "A"
    assert network_backend.sheets['Network Signals'][2][1] == "B"


# Tests for promote_signal
def test_promote_signal_success(network_backend):
    signal = {
        "source_client": "Alice",
        "channel": "email",
        "signal_text": "Referral",
        "mentioned_company": "Beta Inc",
        "timestamp": "2025-03-08T10:00:00",
    }
    add_signal(signal)
    signal_row = 2  # first data row
    res = promote_signal(signal_row)
    assert res["ok"] is True
    # Signal status promoted
    signal_row_data = network_backend.sheets['Network Signals'][signal_row - 1]
    assert signal_row_data[5] == "promoted"
    # Deal appended to Pipeline
    assert len(network_backend.sheets['Pipeline']) == 2  # header + deal
    deal_row = network_backend.sheets['Pipeline'][1]
    # Indices
    client_idx = PIPELINE_HEADERS.index("Client")
    source_idx = PIPELINE_HEADERS.index("Source")
    stage_idx = PIPELINE_HEADERS.index("Stage")
    referred_idx = PIPELINE_HEADERS.index("Referred By")
    network_parent_idx = PIPELINE_HEADERS.index("Network Parent")
    network_notes_idx = PIPELINE_HEADERS.index("Network Notes")
    signal_date_idx = PIPELINE_HEADERS.index("Signal Date")
    assert deal_row[client_idx] == "Beta Inc"
    assert deal_row[source_idx] == "network"
    assert deal_row[stage_idx] == "lead"
    assert deal_row[referred_idx] == "Alice"
    assert deal_row[network_parent_idx] == "Alice"
    assert deal_row[network_notes_idx] == "Referral"
    assert deal_row[signal_date_idx] == "2025-03-08"  # date part of timestamp


def test_promote_signal_atomicity(network_backend):
    signal = {
        "source_client": "Alice",
        "channel": "email",
        "signal_text": "Referral",
        "mentioned_company": "Beta Inc",
        "timestamp": "2025-03-08T10:00:00",
    }
    add_signal(signal)
    signal_row = 2
    # Simulate deal creation failure by making pipeline append fail
    network_backend.fail_append_on = 'Pipeline'
    res = promote_signal(signal_row)
    assert res["ok"] is False
    assert "Deal creation failed" in res["error"]
    # Signal should remain new
    signal_row_data = network_backend.sheets['Network Signals'][signal_row - 1]
    assert signal_row_data[5] == "new"
    # Pipeline should not have any new rows (still only header)
    assert len(network_backend.sheets['Pipeline']) == 1


def test_promote_signal_already_promoted(network_backend):
    signal = {
        "source_client": "Alice",
        "channel": "email",
        "signal_text": "Referral",
        "mentioned_company": "Beta Inc",
    }
    add_signal(signal)
    signal_row = 2
    promote_signal(signal_row)  # first promote
    res2 = promote_signal(signal_row)
    assert res2["ok"] is False
    assert "already promoted" in res2["error"].lower()


def test_promote_signal_invalid_row(network_backend):
    # No signals yet
    res = promote_signal(1)  # header row only
    assert res["ok"] is False
    assert "out of range" in res["error"]
    res = promote_signal(10)
    assert not res["ok"]


# Tests for dismiss_signal
def test_dismiss_signal(network_backend):
    signal = {
        "source_client": "A",
        "channel": "c",
        "signal_text": "t",
        "mentioned_company": "M",
    }
    add_signal(signal)
    signal_row = 2
    res = dismiss_signal(signal_row)
    assert res["ok"] is True
    row = network_backend.sheets['Network Signals'][1]
    assert row[5] == "dismissed"


def test_dismiss_signal_invalid_row(network_backend):
    res = dismiss_signal(1)
    assert not res["ok"]
    assert "out of range" in res["error"]
    res = dismiss_signal(10)
    assert not res["ok"]


# Tests for get_network_tree
def test_get_network_tree_empty(network_backend):
    tree = get_network_tree()
    assert tree == {}
    tree_root = get_network_tree("Alice")
    assert tree_root == {"Alice": []}


def test_get_network_tree_basic(network_backend):
    # Create deals
    create_deal({"client": "C1", "stage": "lead", "referred_by": "Alice", "budget": "1000"})
    create_deal({"client": "C2", "stage": "qualifying", "referred_by": "Alice", "budget": "2000"})
    create_deal({"client": "C3", "stage": "lead", "referred_by": "Bob", "budget": "1500"})
    create_deal({"client": "C4", "stage": "lead"})  # direct, no referrer

    tree = get_network_tree()
    assert "Alice" in tree
    assert "Bob" in tree
    assert len(tree["Alice"]) == 2
    assert len(tree["Bob"]) == 1
    alice_children = {child["client"] for child in tree["Alice"]}
    assert alice_children == {"C1", "C2"}
    bob_children = {child["client"] for child in tree["Bob"]}
    assert bob_children == {"C3"}

    # root filter
    alice_tree = get_network_tree("Alice")
    assert alice_tree == {"Alice": tree["Alice"]}
    # non-existent root
    empty_tree = get_network_tree("Nonexistent")
    assert empty_tree == {"Nonexistent": []}


def test_get_network_tree_self_reference(network_backend):
    # Deal where client refers itself
    create_deal({"client": "X", "stage": "lead", "referred_by": "X", "budget": "1000"})
    tree = get_network_tree()
    assert "X" in tree
    assert len(tree["X"]) == 1
    assert tree["X"][0]["client"] == "X"


# Tests for get_network_value
def test_get_network_value_basic(network_backend):
    # Direct deals for X
    create_deal({"client": "X", "stage": "lead", "budget": "1000"})
    create_deal({"client": "X", "stage": "won", "budget": "5000"})
    # Network deals referred by X
    create_deal({"client": "Y", "stage": "lead", "referred_by": "X", "budget": "2000"})
    create_deal({"client": "Z", "stage": "proposal", "referred_by": "X", "budget": "3000"})
    # Network deal referred by Y (not X)
    create_deal({"client": "W", "stage": "lead", "referred_by": "Y", "budget": "1500"})

    result = get_network_value("X")
    assert result["direct_value"] == 6000
    assert result["network_value"] == 5000
    assert result["total"] == 11000

    # Non-existent client
    res2 = get_network_value("Nonexistent")
    assert res2["direct_value"] == 0
    assert res2["network_value"] == 0
    assert res2["total"] == 0

    # Invalid budget string should be ignored (treated as 0)
    create_deal({"client": "X", "stage": "lead", "budget": "invalid"})
    res3 = get_network_value("X")
    # direct increased by 0
    assert res3["direct_value"] == 6000
    assert res3["total"] == 11000


def test_get_network_value_case_insensitive(network_backend):
    create_deal({"client": "X", "stage": "lead", "budget": "1000"})
    create_deal({"client": "y", "stage": "lead", "referred_by": "X", "budget": "2000"})
    res = get_network_value("x")
    assert res["direct_value"] == 1000
    assert res["network_value"] == 2000


# Tests for check_competitor_guard
def test_check_competitor_guard_pipeline(network_backend):
    # Pipeline deals
    create_deal({"client": "Acme", "stage": "won", "budget": "1000"})
    create_deal({"client": "Beta", "stage": "negotiation", "budget": "2000"})
    create_deal({"client": "Gamma", "stage": "proposal", "budget": "3000"})
    create_deal({"client": "Delta", "stage": "lead", "budget": "500"})
    create_deal({"client": "Epsilon", "stage": "lost", "budget": "600"})

    assert check_competitor_guard("Acme", "any") is False
    assert check_competitor_guard("Beta", "any") is False
    assert check_competitor_guard("Gamma", "any") is False
    assert check_competitor_guard("Delta", "any") is True
    assert check_competitor_guard("Epsilon", "any") is True
    assert check_competitor_guard("Zeta", "any") is True


def test_check_competitor_guard_clients(network_backend):
    clients = network_backend.sheets['Clients']
    clients.append(["ActiveCo", "active"])
    clients.append(["PausedCo", "paused"])
    clients.append(["ArchivedCo", "archived"])

    assert check_competitor_guard("ActiveCo", "any") is False
    assert check_competitor_guard("PausedCo", "any") is False
    assert check_competitor_guard("ArchivedCo", "any") is True
    assert check_competitor_guard("Unknown", "any") is True


def test_check_competitor_guard_case_insensitive(network_backend):
    create_deal({"client": "Acme Corp", "stage": "won", "budget": "1000"})
    assert check_competitor_guard("acme corp", "any") is False
    assert check_competitor_guard("ACME CORP", "any") is False

    network_backend.sheets['Clients'].append(["Beta Ltd", "Active"])
    assert check_competitor_guard("beta ltd", "any") is False


def test_check_competitor_guard_combined(network_backend):
    # Company exists in both Pipeline and Clients should return False
    create_deal({"client": "SharedCo", "stage": "won", "budget": "1000"})
    network_backend.sheets['Clients'].append(["SharedCo", "active"])
    assert check_competitor_guard("SharedCo", "any") is False
