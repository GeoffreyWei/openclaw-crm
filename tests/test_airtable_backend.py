"""Tests for AirtableBackend."""

import os
import pytest
from unittest.mock import MagicMock, patch

from openclaw_crm.backends.airtable_backend import AirtableBackend, _extract_table_name
from openclaw_crm.sheets import SheetResult


# Sample pipeline headers for consistency
PIPELINE_HEADERS = [
    "Client", "Contact", "Source", "Stage", "Budget", "Rate Type",
    "Service", "First Contact", "Last Contact", "Next Action",
    "Due Date", "Notes", "Slack Channel", "Proposal Link",
    "Owner", "Upwork URL", "Probability",
    "Referred By", "Network Parent", "Network Notes", "Signal Date",
]

SAMPLE_PIPELINE_RECORDS = [
    {
        "id": "rec123",
        "fields": {
            "Client": "Acme Corp",
            "Contact": "John Doe",
            "Source": "upwork",
            "Stage": "lead",
            "Budget": "$10,000",
            "Rate Type": "fixed",
            "Service": "Automation",
            "First Contact": "2025-01-15",
            "Last Contact": "2025-01-20",
            "Next Action": "Send proposal",
            "Due Date": "2025-02-01",
            "Notes": "",
            "Slack Channel": "",
            "Proposal Link": "",
            "Owner": "Alice",
            "Upwork URL": "",
            "Probability": "0.1",
            "Referred By": "",
            "Network Parent": "",
            "Network Notes": "",
            "Signal Date": "",
        }
    }
]

SAMPLE_REVENUE_HEADERS = [
    "Timestamp", "Source Client", "Channel", "Signal Text",
    "Mentioned Company", "Status"
]

SAMPLE_REVENUE_RECORDS = [
    {
        "id": "rec456",
        "fields": {
            "Timestamp": "2025-01-18 10:30:00",
            "Source Client": "Acme Corp",
            "Channel": "slack",
            "Signal Text": "They need help with billing",
            "Mentioned Company": "Finance Inc",
            "Status": "new"
        }
    }
]


@pytest.fixture
def backend():
    """Create an AirtableBackend with test credentials."""
    # We'll patch the init to avoid needing real credentials
    with patch.dict(os.environ, {
        "AIRTABLE_BASE_ID": "test_base",
        "AIRTABLE_API_TOKEN": "test_token"
    }):
        yield AirtableBackend()


def test_extract_table_name():
    assert _extract_table_name("Pipeline!A:U") == "Pipeline"
    assert _extract_table_name("'Revenue Log'!A:F") == "Revenue Log"
    assert _extract_table_name("Pipeline") == "Pipeline"


def test_read_pipeline_success(backend):
    # Mock the Table.all method
    with patch.object(backend, "_get_table") as mock_get_table:
        mock_table = MagicMock()
        mock_table.all.return_value = SAMPLE_PIPELINE_RECORDS
        mock_get_table.return_value = mock_table

        result = backend.read("test_base", "Pipeline!A:U")

        assert isinstance(result, SheetResult)
        assert result.success
        assert "values" in result.data
        rows = result.data["values"]
        assert len(rows) == 2  # header + 1 data row
        assert rows[0] == PIPELINE_HEADERS
        data_row = rows[1]
        assert data_row[0] == "Acme Corp"  # Client
        assert data_row[3] == "lead"  # Stage


def test_read_empty_table(backend):
    with patch.object(backend, "_get_table") as mock_get_table:
        mock_table = MagicMock()
        mock_table.all.return_value = []
        mock_get_table.return_value = mock_table

        result = backend.read("test_base", "Pipeline!A:U")
        assert result.success
        assert result.data["values"] == []


def test_read_unknown_table(backend):
    """Test reading from a table not explicitly known; infer headers from first record."""
    with patch.object(backend, "_get_table") as mock_get_table:
        mock_table = MagicMock()
        records = [{"id": "rec1", "fields": {"FieldA": "a", "FieldB": "b"}}]
        mock_table.all.return_value = records
        mock_get_table.return_value = mock_table

        result = backend.read("test_base", "CustomTable!A:B")
        assert result.success
        rows = result.data["values"]
        assert rows[0] == ["FieldA", "FieldB"]
        assert rows[1] == ["a", "b"]


def test_append_pipeline(backend):
    with patch.object(backend, "_get_table") as mock_get_table:
        mock_table = MagicMock()
        mock_get_table.return_value = mock_table

        row = [
            "NewCorp", "Jane Smith", "inbound", "qualifying", "$20,000", "hourly",
            "Consulting", "2025-02-01", "2025-02-05", "Follow up", "", "", "", "",
            "Bob", "", "", "", "", "", ""
        ]
        result = backend.append("test_base", "Pipeline!A:U", [row])

        assert result.success
        assert result.data["inserted_rows"] == 1
        mock_table.create.assert_called_once()
        # Verify the dict passed to create matches headers
        call_args = mock_table.create.call_args[0][0]
        for i, header in enumerate(PIPELINE_HEADERS):
            assert call_args[header] == row[i]


def test_append_multiple_rows(backend):
    with patch.object(backend, "_get_table") as mock_get_table:
        mock_table = MagicMock()
        mock_get_table.return_value = mock_table

        rows = [
            ["Client1", "Contact1", "upwork", "lead", "5000", "fixed", "Service1", "", "", "", "", "", "", "", "", "", "", "", "", "", ""],
            ["Client2", "Contact2", "network", "proposal", "10000", "hourly", "Service2", "", "", "", "", "", "", "", "", "", "", "", "", "", ""],
        ]
        result = backend.append("test_base", "Pipeline!A:U", rows)
        assert result.success
        assert result.data["inserted_rows"] == 2
        assert mock_table.create.call_count == 2


def test_update_pipeline_success(backend):
    with patch.object(backend, "_get_table") as mock_get_table:
        mock_table = MagicMock()
        mock_table.all.return_value = SAMPLE_PIPELINE_RECORDS
        mock_table.update.return_value = {}
        mock_get_table.return_value = mock_table

        # Build an update row: all fields, we'll change Stage to "proposal"
        row = [
            "Acme Corp", "John Doe", "upwork", "proposal", "$10,000", "fixed",
            "Automation", "2025-01-15", "2025-01-20", "Send proposal", "2025-02-01", "",
            "", "", "Alice", "", "0.5", "", "", "", ""
        ]
        result = backend.update("test_base", "Pipeline!A5:U5", [row])

        assert result.success
        assert result.data["updated_rows"] == 1
        mock_table.update.assert_called_once()
        update_id, update_dict = mock_table.update.call_args[0]
        assert update_id == "rec123"
        assert update_dict["Stage"] == "proposal"


def test_update_pipeline_client_not_found(backend):
    with patch.object(backend, "_get_table") as mock_get_table:
        mock_table = MagicMock()
        mock_table.all.return_value = SAMPLE_PIPELINE_RECORDS  # Contains Acme, not Unknown
        mock_get_table.return_value = mock_table

        row = ["Unknown Corp", "", "upwork", "lead", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", ""]
        result = backend.update("test_base", "Pipeline!A2:U2", [row])
        assert result.success
        assert result.data["updated_rows"] == 0


def test_update_revenue_log(backend):
    with patch.object(backend, "_get_table") as mock_get_table:
        mock_table = MagicMock()
        mock_table.all.return_value = SAMPLE_REVENUE_RECORDS
        mock_table.update.return_value = {}
        mock_get_table.return_value = mock_table

        row = [
            "2025-01-18 10:30:00",  # Timestamp
            "Acme Corp",  # Source Client
            "slack",
            "Updated text",
            "Finance Inc",
            "promoted"
        ]
        result = backend.update("test_base", "'Revenue Log'!A2:F2", [row])
        assert result.success
        assert result.data["updated_rows"] == 1
        mock_table.update.assert_called_once()


def test_error_handling_missing_config():
    with patch.dict(os.environ, {}, clear=True):
        with pytest.raises(ValueError, match="base_id"):
            AirtableBackend()


def test_api_error_on_read(backend):
    with patch.object(backend, "_get_table") as mock_get_table:
        mock_table = MagicMock()
        mock_table.all.side_effect = Exception("API error 403")
        mock_get_table.return_value = mock_table

        result = backend.read("test_base", "Pipeline!A:U")
        assert not result.success
        assert "API error 403" in result.error
