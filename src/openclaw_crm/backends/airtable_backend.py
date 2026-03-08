"""Airtable backend for openclaw-crm.

Provides a SheetsBackend implementation using the Airtable API via pyairtable.
"""

from __future__ import annotations

import os
import re
from typing import Any

from openclaw_crm.config import load_config
from openclaw_crm.sheets import SheetsBackend, SheetResult

try:
    from pyairtable import Table
except ImportError as e:
    raise ImportError(
        "pyairtable is required for AirtableBackend. "
        "Install it with: pip install openclaw-crm[airtable]"
    ) from e

# Import Pipeline headers to ensure correct field order
try:
    from openclaw_crm.pipeline import HEADERS as PIPELINE_HEADERS
except ImportError:
    # Fallback if pipeline not available during initial import
    PIPELINE_HEADERS = [
        "Client", "Contact", "Source", "Stage", "Budget", "Rate Type",
        "Service", "First Contact", "Last Contact", "Next Action",
        "Due Date", "Notes", "Slack Channel", "Proposal Link",
        "Owner", "Upwork URL", "Probability",
        "Referred By", "Network Parent", "Network Notes", "Signal Date",
    ]

# Headers for Revenue Log table (Network Signals)
REVENUE_HEADERS = [
    "Timestamp", "Source Client", "Channel", "Signal Text",
    "Mentioned Company", "Status"
]


def _extract_table_name(range_: str) -> str:
    """Extract the table name from an A1 notation range string.

    Examples:
        "Pipeline!A:U" -> "Pipeline"
        "'Revenue Log'!A:F" -> "Revenue Log"
    """
    # Split on '!' to separate sheet name from cell range
    if "!" in range_:
        table_part = range_.split("!", 1)[0]
    else:
        table_part = range_
    # Strip surrounding quotes if present
    if table_part.startswith("'") and table_part.endswith("'"):
        table_part = table_part[1:-1]
    return table_part


class AirtableBackend(SheetsBackend):
    """Airtable implementation of SheetsBackend.

    Configuration:
        - Environment variables: AIRTABLE_BASE_ID, AIRTABLE_API_TOKEN
        - Or in config file under `airtable` key: base_id, api_token
    """

    def __init__(self, base_id: str | None = None, api_token: str | None = None) -> None:
        # Load configuration from env or config file
        if base_id is None:
            base_id = os.getenv("AIRTABLE_BASE_ID")
            if not base_id:
                cfg = load_config()
                base_id = cfg.get("airtable", {}).get("base_id", "")
        if api_token is None:
            api_token = os.getenv("AIRTABLE_API_TOKEN")
            if not api_token:
                cfg = load_config()
                api_token = cfg.get("airtable", {}).get("api_token", "")

        if not base_id:
            raise ValueError("Airtable base_id is required (set AIRTABLE_BASE_ID or config)")
        if not api_token:
            raise ValueError("Airtable api_token is required (set AIRTABLE_API_TOKEN or config)")

        self.base_id = base_id
        self.api_token = api_token

    def _get_table(self, range_: str) -> Table:
        """Get an Airtable Table instance for the given range."""
        table_name = _extract_table_name(range_)
        return Table(self.base_id, self.api_token, table_name)

    def _get_headers(self, table_name: str) -> list[str]:
        """Get the expected header order for a given table."""
        if table_name == "Pipeline":
            return PIPELINE_HEADERS
        elif table_name == "Revenue Log":
            return REVENUE_HEADERS
        else:
            # For unknown tables, we'll derive headers from the first record in read.
            # During append/update we need headers; if we don't know them, we'll raise.
            raise ValueError(f"Unknown table '{table_name}'. Supported: Pipeline, Revenue Log")

    def read(self, spreadsheet_id: str, range_: str) -> SheetResult:
        """Read records from an Airtable table."""
        try:
            table = self._get_table(range_)
            records = table.all()
        except Exception as e:
            return SheetResult(success=False, data=None, error=str(e))

        if not records:
            return SheetResult(success=True, data={"values": []})

        table_name = _extract_table_name(range_)
        try:
            headers = self._get_headers(table_name)
        except ValueError:
            # Unknown table; infer headers from the first record's fields
            headers = list(records[0]["fields"].keys())

        # Build rows
        rows = [headers]
        for rec in records:
            fields = rec.get("fields", {})
            row = [fields.get(h, "") for h in headers]
            rows.append(row)

        return SheetResult(success=True, data={"values": rows})

    def append(self, spreadsheet_id: str, range_: str, values: list[list[str]]) -> SheetResult:
        """Append rows to an Airtable table."""
        if not values:
            return SheetResult(success=True, data={"inserted_rows": 0})

        table_name = _extract_table_name(range_)
        try:
            headers = self._get_headers(table_name)
        except ValueError as e:
            return SheetResult(success=False, data=None, error=str(e))

        table = self._get_table(range_)
        inserted = 0
        try:
            for row in values:
                # Pad row to match headers length if needed
                if len(row) < len(headers):
                    row = row + [""] * (len(headers) - len(row))
                elif len(row) > len(headers):
                    row = row[:len(headers)]
                row_dict = dict(zip(headers, row))
                table.create(row_dict)
                inserted += 1
        except Exception as e:
            return SheetResult(success=False, data=None, error=str(e))

        return SheetResult(success=True, data={"inserted_rows": inserted})

    def update(self, spreadsheet_id: str, range_: str, values: list[list[str]]) -> SheetResult:
        """Update rows in an Airtable table.

        The update identifies records by matching the 'Client' field.
        For Revenue Log, it matches by 'Timestamp' and 'Source Client'?
        Simpler: for Revenue Log, we might not need update; but implement generic.
        We'll use 'Client' if present, otherwise skip.
        """
        if not values:
            return SheetResult(success=True, data={"updated_rows": 0})

        table_name = _extract_table_name(range_)
        try:
            headers = self._get_headers(table_name)
        except ValueError as e:
            return SheetResult(success=False, data=None, error=str(e))

        table = self._get_table(range_)
        updated = 0
        try:
            for row in values:
                if len(row) < len(headers):
                    row = row + [""] * (len(headers) - len(row))
                row_dict = dict(zip(headers, row))

                # Determine the identifier for the record
                # For Pipeline, use 'Client' field; for Revenue Log, maybe use combination of Timestamp and Source Client?
                if table_name == "Pipeline":
                    client = row_dict.get("Client", "")
                    if not client:
                        continue
                    # Find record by Client (case-insensitive match? We'll do exact)
                    records = table.all()
                    rec_id = None
                    for rec in records:
                        fields = rec.get("fields", {})
                        if fields.get("Client") == client:
                            rec_id = rec["id"]
                            break
                    if rec_id:
                        table.update(rec_id, row_dict)
                        updated += 1
                elif table_name == "Revenue Log":
                    # For revenue log, we could match on Timestamp + Source Client, but update not frequently used.
                    # Try to find a matching record with same Timestamp and Source Client.
                    ts = row_dict.get("Timestamp", "")
                    src = row_dict.get("Source Client", "")
                    if not ts or not src:
                        continue
                    records = table.all()
                    rec_id = None
                    for rec in records:
                        fields = rec.get("fields", {})
                        if fields.get("Timestamp") == ts and fields.get("Source Client") == src:
                            rec_id = rec["id"]
                            break
                    if rec_id:
                        table.update(rec_id, row_dict)
                        updated += 1
                else:
                    # Generic: cannot determine identifier
                    continue
        except Exception as e:
            return SheetResult(success=False, data=None, error=str(e))

        return SheetResult(success=True, data={"updated_rows": updated})
