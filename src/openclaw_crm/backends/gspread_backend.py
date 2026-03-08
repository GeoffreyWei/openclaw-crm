"""Gspread backend for Google Sheets integration.

This backend uses the gspread library to interact with Google Sheets via the
Google Sheets API. It requires a service account key file.

Setup:
  1. Install with: pip install openclaw-crm[gspread]
  2. Set environment variable GOOGLE_APPLICATION_CREDENTIALS to the path to your
     service account JSON key file.
  3. Set GSPREAD_SHEET_ID (or pass spreadsheet_id to methods) with your Google Sheet ID.

Usage:
    from openclaw_crm.backends import GspreadBackend
    from openclaw_crm.sheets import set_backend

    backend = GspreadBackend()  # reads credentials from env
    set_backend(backend)

    # Now use pipeline functions as usual
    from openclaw_crm.pipeline import create_deal, get_pipeline
    create_deal({"client": "Acme", "stage": "lead"})
"""

from __future__ import annotations

import os
from typing import Optional

from ..sheets import SheetsBackend, SheetResult

try:
    import gspread
    from gspread.exceptions import APIError, SpreadsheetNotFound, WorksheetNotFound
    GSPREAD_AVAILABLE = True
except ImportError:
    GSPREAD_AVAILABLE = False
    APIError = SpreadsheetNotFound = WorksheetNotFound = Exception  # type: ignore


class GspreadBackend(SheetsBackend):
    """Google Sheets backend using gspread."""

    def __init__(self, credentials_path: Optional[str] = None) -> None:
        """Initialize the gspread client.

        Args:
            credentials_path: Path to the service account JSON key file. If None,
                uses the path from GOOGLE_APPLICATION_CREDENTIALS env var or
                gspread's default discovery.
        """
        if not GSPREAD_AVAILABLE:
            raise ImportError(
                "gspread is not installed. Install with: pip install openclaw-crm[gspread]"
            )

        try:
            if credentials_path:
                self.gc = gspread.service_account(filename=credentials_path)
            else:
                # Uses GOOGLE_APPLICATION_CREDENTIALS env var automatically
                self.gc = gspread.service_account()
        except Exception as e:
            raise RuntimeError(
                f"Failed to initialize gspread client. "
                f"Ensure GOOGLE_APPLICATION_CREDENTIALS is set and valid. Error: {e}"
            ) from e

    def _parse_range(self, range_: str) -> tuple[str, Optional[str]]:
        """Parse a range string into worksheet name and optional cell range.

        Args:
            range_: A1 notation range, optionally prefixed with worksheet name.
                Examples: "Pipeline", "Pipeline!A2:U10", "Network!A1".

        Returns:
            Tuple of (worksheet_name, cell_range). cell_range is None if only
            worksheet name is provided (meaning entire sheet).
        """
        if "!" in range_:
            parts = range_.split("!", 1)
            worksheet_name = parts[0].strip("'\" ")
            cell_range = parts[1].strip()
            return worksheet_name, cell_range
        else:
            return range_, None

    def read(self, spreadsheet_id: str, range_: str) -> SheetResult:
        """Read data from a spreadsheet range.

        Args:
            spreadsheet_id: The Google Spreadsheet ID.
            range_: The range to read (e.g., "Pipeline", "Pipeline!A2:U10").

        Returns:
            SheetResult with data={"values": list[list[str]]} containing the values.
        """
        try:
            sh = self.gc.open_by_key(spreadsheet_id)
            worksheet_name, cell_range = self._parse_range(range_)
            try:
                worksheet = sh.worksheet(worksheet_name)
            except WorksheetNotFound as e:
                return SheetResult(
                    success=False,
                    data=None,
                    error=f"Worksheet '{worksheet_name}' not found: {e}"
                )

            if cell_range:
                values = worksheet.get(cell_range)
            else:
                values = worksheet.get_all_values()

            return SheetResult(success=True, data={"values": values})
        except (SpreadsheetNotFound, APIError) as e:
            return SheetResult(success=False, data=None, error=f"API error: {e}")
        except Exception as e:
            return SheetResult(success=False, data=None, error=str(e))

    def append(self, spreadsheet_id: str, range_: str, values: list[list[str]]) -> SheetResult:
        """Append rows to the end of a worksheet.

        Note: The range_ parameter is used only to identify the worksheet (e.g., "Pipeline").
        The actual append always occurs at the bottom of the worksheet.

        Args:
            spreadsheet_id: The Google Spreadsheet ID.
            range_: Worksheet name (e.g., "Pipeline").
            values: List of rows to append (each row is a list of values).

        Returns:
            SheetResult with data={"appended_rows": int} on success.
        """
        if not values:
            return SheetResult(success=True, data={"appended_rows": 0})

        try:
            sh = self.gc.open_by_key(spreadsheet_id)
            worksheet_name, _ = self._parse_range(range_)
            try:
                worksheet = sh.worksheet(worksheet_name)
            except WorksheetNotFound as e:
                return SheetResult(
                    success=False,
                    data=None,
                    error=f"Worksheet '{worksheet_name}' not found: {e}"
                )

            # gspread's append_rows adds to the bottom
            worksheet.append_rows(
                values,
                value_input_option="USER_ENTERED",
                insert_data_option="INSERT_ROWS"
            )
            return SheetResult(success=True, data={"appended_rows": len(values)})
        except (SpreadsheetNotFound, APIError) as e:
            return SheetResult(success=False, data=None, error=f"API error: {e}")
        except Exception as e:
            return SheetResult(success=False, data=None, error=str(e))

    def update(self, spreadsheet_id: str, range_: str, values: list[list[str]]) -> SheetResult:
        """Update cells in a worksheet with new values.

        Args:
            spreadsheet_id: The Google Spreadsheet ID.
            range_: A1 notation range with worksheet name, e.g., "Pipeline!A2:U2".
            values: 2D list of values to write. Must match the dimensions of the range.

        Returns:
            SheetResult with data={"updated_cells": int} on success.
        """
        if not values:
            return SheetResult(success=False, data=None, error="No values provided")

        try:
            sh = self.gc.open_by_key(spreadsheet_id)
            worksheet_name, cell_range = self._parse_range(range_)
            if cell_range is None:
                return SheetResult(
                    success=False,
                    data=None,
                    error="update() requires a cell range (e.g., 'Sheet1!A2:U2')"
                )

            try:
                worksheet = sh.worksheet(worksheet_name)
            except WorksheetNotFound as e:
                return SheetResult(
                    success=False,
                    data=None,
                    error=f"Worksheet '{worksheet_name}' not found: {e}"
                )

            worksheet.update(cell_range, values, value_input_option="USER_ENTERED")
            # Count total cells updated
            total_cells = sum(len(row) for row in values)
            return SheetResult(success=True, data={"updated_cells": total_cells})
        except (SpreadsheetNotFound, APIError) as e:
            return SheetResult(success=False, data=None, error=f"API error: {e}")
        except Exception as e:
            return SheetResult(success=False, data=None, error=str(e))
