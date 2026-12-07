from __future__ import annotations

import os
import json
import asyncio
import functools

from typing import Sequence

# API
from src.data.api import *
# Load
from src.utils import loader
# Logger
from src.utils import Logger

# Google Spreadsheat
from google.oauth2.service_account import Credentials
import gspread
from gspread import Spreadsheet, Worksheet
from gspread.worksheet import JSONResponse

class SpreadManager():
    scope: list[str]
    creds: Credentials | None
    client: gspread.Client | None
    # Spreads cache
    spreads: dict[str, Spreadsheet]
    
    def __init__(self):
        self.scope = [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive"
        ]
        self.creds = None
        self.client = None

        # Spreads cache
        self.spreads = {}
        
        # Initialize connection
        try:
            # Ensure that creds.json exists in the project directory
            #self.creds = Credentials.from_service_account_file('creds.json', scopes=self.scope)
            
            # If json is already loaded
            if GOOGLE_SHEETS_CREDS_JSON:
                creds_json = GOOGLE_SHEETS_CREDS_JSON
                creds_dict = json.loads(creds_json)
            else:
                creds_dict = loader.load_data("creds.json", is_asset=False)
            
            self.creds = Credentials.from_service_account_info(creds_dict, scopes=self.scope)
            self.client = gspread.authorize(self.creds)
            Logger.info("✅ Google Sheets API connected!")
        except Exception as e:
            Logger.warning(f"❌ Google Sheets API connect error: {e}")

    @staticmethod
    async def run_blocking(func, *args, **kwargs):
        """Auxiliary tool: Add synchronized functions to a thread pool for execution."""
        loop = asyncio.get_running_loop()
        # Use partial fixed parameters to assign the task to a pre-defined Executor for execution.
        return await loop.run_in_executor(None, functools.partial(func, *args, **kwargs))
    
    def get_spreadsheet(self, spreadsheet_name: str) -> Spreadsheet:
        """Get spreadsheet by name (sync)"""
        if not self.client:
            return None

        if spreadsheet_name in self.spreads:
            return self.spreads[spreadsheet_name]
        
        try:
            Logger.info(f"Getting spread '{spreadsheet_name}'")
            spread = self.client.open(spreadsheet_name)
            Logger.info(f"Got spread '{spreadsheet_name}'")
            self.spreads[spreadsheet_name] = spread
            return spread
        except gspread.exceptions.SpreadsheetNotFound:
            Logger.warning(f"❌ Cannot find spreadsheet:'{spreadsheet_name}'. Please check that the name is correct and that permissions have been shared with the Service Account.")
            return None
        except Exception as e:
            Logger.warning(f"❌ An unknown error occurred while opening the spreadsheet: {e}")
            return None
    
    def sync_creat_worksheet(self, spread: Spreadsheet, worksheet_name: str, headers: list[str]) -> Worksheet:
        new_sheet = spread.add_worksheet(title=worksheet_name, rows="1000", cols="26")
        new_sheet.append_row(headers)
        Logger.info(f"✅ Created new worksheet '{worksheet_name}' and added headers")
        return new_sheet
    
    # -- Get worksheet API --
    def sync_get_worksheet(self, spreadsheet_name: str, worksheet_name: str) -> Worksheet | None:
        """Get worksheet in spreadsheet (sync)"""
        if not self.client:
            return None

        spread = self.get_spreadsheet(spreadsheet_name)
        if not spread:
            return None

        try:
            # Try to retrieve the worksheet named after 'name'
            Logger.info(f"Getting worksheet '{worksheet_name}' from spread '{spreadsheet_name}'")
            worksheet = spread.worksheet(worksheet_name)
            Logger.info(f"Got worksheet '{worksheet_name}' from spread '{spreadsheet_name}'")
            return worksheet
        except gspread.exceptions.WorksheetNotFound:
            Logger.warning(f"Worksheet named {worksheet_name} not found")

    async def get_worksheet(self, spreadsheet_name: str, worksheet_name: str) -> Worksheet | None:
        """Get worksheet in spreadsheet (async)"""
        return await self.run_blocking(self.sync_get_worksheet, spreadsheet_name, worksheet_name)
    
    async def get_or_create_worksheet(self, spreadsheet_name: str, worksheet_name: str, headers: list[str]) -> Worksheet | None:
        """Get or create worksheet in spreadsheet (async)"""
        return await self.run_blocking(self.sync_get_or_create_worksheet, spreadsheet_name, worksheet_name, headers)
        
    def sync_get_or_create_worksheet(self, spreadsheet_name: str, worksheet_name: str, headers: list[str]) -> Worksheet | None:
        """Get or create worksheet in spreadsheet (sync)"""
        if not self.client:
            return None
        
        Logger.info(f"Getting worksheet '{worksheet_name}' from spread '{spreadsheet_name}'")
        spread = self.get_spreadsheet(spreadsheet_name)
        if not spread:
            Logger.warning(f"Failed getting worksheet '{worksheet_name} from spread '{spreadsheet_name}''")
            return None
        Logger.info(f"Got worksheet '{worksheet_name}' from spread '{spreadsheet_name}'")

        try:
            # Try to retrieve the worksheet named after 'name'
            return spread.worksheet(worksheet_name)
        except gspread.exceptions.WorksheetNotFound:
            # If it does not exist, create a new worksheet and initialize the fields.
            new_sheet = self.sync_creat_worksheet(spread, worksheet_name, headers)
            return new_sheet
    
    def sync_sheet_append_row(self, sheet: Worksheet, values: Sequence[str | int | float]) -> JSONResponse:
        return sheet.append_row(values)
    
    async def sheet_append_row(self, sheet: Worksheet, values: Sequence[str | int | float]) -> JSONResponse:
        """Sheet append row asynchronously"""
        return await self.run_blocking(self.sync_sheet_append_row, sheet, values)
    
    def sync_sheet_append_rows(self, sheet: Worksheet, values: Sequence[Sequence[str | int | float]]) -> JSONResponse:
        return sheet.append_rows(values)
    
    async def sheet_append_rows(self, sheet: Worksheet, values: Sequence[Sequence[str | int | float]]) -> JSONResponse:
        """Sheet append rows asynchronously"""
        return await self.run_blocking(self.sync_sheet_append_rows, sheet, values)
    
    def sync_sheet_get_all_records(self, sheet: Worksheet) -> list[dict[str, int | float | str]]:
        return sheet.get_all_records()
    
    async def sheet_get_all_records(self, sheet: Worksheet) -> list[dict[str, int | float | str]]:
        return await self.run_blocking(self.sync_sheet_get_all_records, sheet)
    
    def sync_sheet_find_row(self, sheet: Worksheet, query: str, in_column: int | None = None) -> int | None:
        """
        Find row index (1-based index) matching the query string.
        Optionally specify `in_column` (1-based index for column) to speed up search.
        """
        try:
            cell = sheet.find(str(query), in_column=in_column)
            return cell.row if cell else None
        except Exception as e:
            Logger.warning(f"Error finding row for query '{query}': {e}")
            return None

    async def sheet_find_row(self, sheet: Worksheet, query: str, in_column: int | None = None) -> int | None:
        """Find row index matching the query asynchronously."""
        return await self.run_blocking(self.sync_sheet_find_row, sheet, query, in_column)

    def sync_sheet_update_row(self, sheet: Worksheet, row_index: int, values: Sequence[str | int | float]):
        """
        Update an entire row by row_index (1-based indexing, row 1 is usually the header).
        Example: update_row(sheet, 2, ["ID001", "Alice", 95])
        """
        return sheet.update(f"A{row_index}", [list(values)])

    async def sheet_update_row(self, sheet: Worksheet, row_index: int, values: Sequence[str | int | float]):
        """Update an entire row asynchronously."""
        return await self.run_blocking(self.sync_sheet_update_row, sheet, row_index, values)

    def sync_sheet_update_cell(self, sheet: Worksheet, row_index: int, col_index: int, value: str | int | float):
        """
        Update a single cell by row_index and col_index (both 1-based indexing).
        Example: update_cell(sheet, 2, 3, 100) -> updates row 2, column 3 to 100
        """
        return sheet.update_cell(row_index, col_index, value)

    async def sheet_update_cell(self, sheet: Worksheet, row_index: int, col_index: int, value: str | int | float):
        """Update a single cell asynchronously."""
        return await self.run_blocking(self.sync_sheet_update_cell, sheet, row_index, col_index, value)

    def sync_sheet_update_record_by_key(
        self, 
        sheet: Worksheet, 
        key_column_name: str, 
        key_value: str | int | float, 
        updated_fields: dict[str, str | int | float]
    ) -> bool:
        """
        High-level DB utility: Finds a row where `key_column_name` equals `key_value`,
        and updates only the columns specified in `updated_fields`.
        
        Example:
            spread_manager.sync_sheet_update_record_by_key(
                sheet, 
                key_column_name="user_id", 
                key_value=12345, 
                updated_fields={"coins": 500, "level": 10}
            )
        """
        headers = sheet.row_values(1)
        if key_column_name not in headers:
            Logger.warning(f"Key column '{key_column_name}' not found in worksheet headers.")
            return False

        key_col_idx = headers.index(key_column_name) + 1
        cell = sheet.find(str(key_value), in_column=key_col_idx)
        if not cell:
            Logger.warning(f"Key value '{key_value}' not found in column '{key_column_name}'.")
            return False

        row_idx = cell.row
        current_row = sheet.row_values(row_idx)
        
        # Pad row values if length is shorter than headers
        while len(current_row) < len(headers):
            current_row.append("")

        # Update matching columns in row
        for field_name, new_val in updated_fields.items():
            if field_name in headers:
                col_i = headers.index(field_name)
                current_row[col_i] = new_val

        sheet.update(f"A{row_idx}", [current_row])
        Logger.info(f"✅ Record in row {row_idx} ({key_column_name}={key_value}) updated successfully!")
        return True

    async def sheet_update_record_by_key(
        self, 
        sheet: Worksheet, 
        key_column_name: str, 
        key_value: str | int | float, 
        updated_fields: dict[str, str | int | float]
    ) -> bool:
        """Update a record by key field asynchronously."""
        return await self.run_blocking(
            self.sync_sheet_update_record_by_key, 
            sheet, 
            key_column_name, 
            key_value, 
            updated_fields
        )
    
    def sync_sheet_delete_row(self, sheet: Worksheet, row_index: int):
        """Delete a row by row index (1-based indexing)."""
        return sheet.delete_rows(row_index)

    async def sheet_delete_row(self, sheet: Worksheet, row_index: int):
        """Delete a row asynchronously."""
        return await self.run_blocking(self.sync_sheet_delete_row, sheet, row_index)

    def sync_sheet_overwrite_all(self, sheet: Worksheet, headers: list[str], rows: Sequence[Sequence[str | int | float]]):
        """
        Clear worksheet and rewrite headers + all current rows.
        Ideal for syncing key-value stores where items may have been deleted.
        """
        sheet.clear()
        data = [headers] + [list(r) for r in rows]
        return sheet.update("A1", data)

    async def sheet_overwrite_all(self, sheet: Worksheet, headers: list[str], rows: Sequence[Sequence[str | int | float]]):
        """Overwrite worksheet asynchronously."""
        return await self.run_blocking(self.sync_sheet_overwrite_all, sheet, headers, rows)
    