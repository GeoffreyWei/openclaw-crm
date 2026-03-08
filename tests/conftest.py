"""Test infrastructure for pipeline with MockBackend."""

import os
import pytest
from datetime import date

from openclaw_crm.sheets import SheetsBackend, SheetResult, set_backend
from openclaw_crm.config import clear_config_cache
from openclaw_crm.pipeline import HEADERS


class MockBackend(SheetsBackend):
    """In-memory mock backend for SheetsBackend."""

    def __init__(self):
        # Data stored as list of rows (list of lists), first row is headers.
        self.data: list[list[str]] = []

    def read(self, spreadsheet_id: str, range_: str) -> SheetResult:
        # Return a copy to prevent mutation
        values = [row[:] for row in self.data]
        return SheetResult(success=True, data={"values": values})

    def append(self, spreadsheet_id: str, range_: str, values: list[list[str]]) -> SheetResult:
        # Append each row to self.data
        for row in values:
            self.data.append(row[:])
        return SheetResult(success=True, data=None)

    def update(self, spreadsheet_id: str, range_: str, values: list[list[str]]) -> SheetResult:
        if not values:
            return SheetResult(success=False, data=None, error="No rows provided")
        # Parse range to get row number (1-indexed)
        try:
            # Remove sheet name and extract row number from start cell
            # e.g., "Pipeline!A2:U2" -> "A2"
            cell_part = range_.split("!", 1)[1].split(":", 1)[0]
            row_str = "".join(filter(str.isdigit, cell_part))
            row_num = int(row_str) if row_str else 1
        except Exception as e:
            return SheetResult(success=False, data=None, error=f"Invalid range: {e}")
        if row_num < 1 or row_num > len(self.data):
            return SheetResult(success=False, data=None, error=f"Row {row_num} out of range (1-{len(self.data)})")
        # Replace the row at index row_num-1 with the first provided row
        self.data[row_num - 1] = values[0][:]
        return SheetResult(success=True, data=None)


@pytest.fixture
def mock_backend():
    """Setup a fresh MockBackend with headers and environment for each test."""
    # Set environment variables
    os.environ["CRM_SPREADSHEET_ID"] = "test_spreadsheet"
    clear_config_cache()
    # Create new backend
    backend = MockBackend()
    # Initialize with header row using HEADERS from pipeline
    backend.data = [HEADERS.copy()]  # copy to avoid accidental modifications
    set_backend(backend)
    yield backend
    # Cleanup
    set_backend(None)
    # Remove env var if present
    if "CRM_SPREADSHEET_ID" in os.environ:
        del os.environ["CRM_SPREADSHEET_ID"]
