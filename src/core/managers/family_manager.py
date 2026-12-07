from __future__ import annotations

import json
import random
import asyncio
from collections import defaultdict

import discord
from discord import User, Member
from discord import Interaction
from discord.app_commands import AppCommand

# Bot
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from src.core.bot_engine import BotEngine

# API
from src.data.api import *
# Load
from src.utils import loader
# Logger
from src.utils import Logger

# Member Data, Grocery items data
from src.utils import MemberData, Grocery, typed_dict_get_keys

# Google Spreadsheat
import gspread
from gspread import Spreadsheet, Worksheet
from src.core.managers import SpreadManager

class FamilyManager():
    # Spreads
    spread_manager: SpreadManager
    gemini_spreadsheet_name: str | None
    family_spreadsheet_name: str | None

    # Bot
    bot: BotEngine | None
    
    # Target Channel IDs
    agent_channel_id_map: dict[str, str]
    
    # Groceries
    grocery_dict: defaultdict[str, Grocery]
    grocery_updated: bool
    
    # Notes
    notes: list[dict[str, str]]
    notes_updated: bool

    # --- Family members ---
    family_members: list[User | Member]
    family_member_ids: list[int]
    family_member_names: list[str]
    family_member_roles: list[str]
    family_member_datas: list[MemberData]
    family_member_data_map: dict[int, MemberData] # {ID, data}
    role_name_member_map: dict[str, User | Member] # {role, User | Member}
    member_id_role_name_map: dict[int, str]
    
    def __init__(self, spread_manager: SpreadManager):
        self.spread_manager = spread_manager
        # Please ensure that the correct spreadsheet name is entered in the environmental variables or here.
        self.gemini_spreadsheet_name = HISTORY_SPREADSHEET_NAME
        self.family_spreadsheet_name = FAMILY_SPREADSHEET_NAME
        
        # Bot
        self.bot = None
        
        # Groceries
        def get_default_grocery() -> Grocery:
            grocery: Grocery = {"item_name": "Null", "amount": 0, "unit": "", "last_recorded_by": ""}
            return grocery
        
        self.grocery_dict = defaultdict(get_default_grocery)
        self.grocery_updated = False
        
        # Notes
        self.notes = []
        self.notes_updated = False

        # --- Family members ---
        self.family_members = []
        self.family_member_ids = []
        self.family_member_names = []
        self.family_member_roles = []
        self.family_member_datas = []
        self.family_member_data_map = {}
        self.role_name_member_map = {}
        self.member_id_role_name_map = {}
        
        # -- Target Channel IDs --
        self.agent_channel_id_map = {}
    
    async def setup(self):
        tasks_to_setup = [
            self.load_in_all_agent_channel_from_spread(),     # Target Channel IDs
            self.load_in_all_member_from_spread(),            # Member IDs
            self.load_in_all_grocery_from_spread(),           # Grocery data
            self.load_in_all_notes_from_spread()              # Notes data
        ]
        
        await asyncio.gather(*tasks_to_setup)
    
    async def load_in_all_agent_channel_from_spread(self):
        # -- Target Channel IDs --
        Logger.info("Loading agent channel ids from spread")
        channel_sheet = await self.get_channel_work_sheet()
        channel_rows = await self.spread_manager.sheet_get_all_records(channel_sheet)
        for row in channel_rows:
            key = row["guild_id"]
            val = row["channel_id"]
            self.agent_channel_id_map[key] = val
        Logger.info(f"agent_channel_id_map = {self.agent_channel_id_map}")
    
    async def load_in_all_member_from_spread(self):
        # --- Member IDs ---
        Logger.info("Loading member data from spread")
        member_sheet = await self.get_member_work_sheet()
        member_rows = await self.spread_manager.sheet_get_all_records(member_sheet)
        self.family_member_datas = member_rows
        for member_dat in self.family_member_datas:
            member_id = member_dat["id"]
            member_name = member_dat["name"]
            member_role = member_dat["role"]
            self.family_member_ids.append(member_id)
            self.family_member_names.append(member_name)
            self.family_member_roles.append(member_role)
            self.family_member_data_map[member_id] = member_dat
        Logger.info(f"Got {len(self.family_member_ids)} family member datas")
        Logger.info(f"Family member IDs: {self.family_member_ids}")
    
    async def load_in_all_grocery_from_spread(self):
        """Load in all grocery data from spread and pass into grocery_dict"""
        # --- Grocery data ---
        Logger.info("Loading grocery data from spread")
        grocery_dats = await self.read_all_grocery_from_spread()
        if not grocery_dats:
            return
        
        for grocery_dat in grocery_dats:
            grocery_name = grocery_dat["item_name"]
            self.grocery_dict[grocery_name] = grocery_dat
    
    async def load_in_all_notes_from_spread(self):
        """Load in all notes data from spread and pass into notes"""
        # --- Notes data ---
        Logger.info("Loading notes data from spread")
        notes_dat = await self.read_all_notes_from_spread()
        if not notes_dat:
            return
        
        self.notes.extend(notes_dat)
    
    async def pass_bot(self, bot: BotEngine):
        """Pass the bot to family_manager, and get the members"""
        self.bot = bot
        if self.bot is not None:
            Logger.info(f"Bot {self.bot.__class__.__name__} passed to family_manager")
            await self._get_members()
        else:
            Logger.warning("Error passing bot")

    async def _get_members(self):
        for member_id in self.family_member_ids:
            try:
                member = self.bot.get_user(member_id)
                if not member:
                    member = await self.bot.fetch_user(member_id)
                if member:
                    self.family_members.append(member)
                    if not self.bot.owner:
                        await self.bot.is_owner(member)
                    member_dat = self.get_member_data_by_id(member_id)
                    member_role = member_dat["role"]
                    self.role_name_member_map[member_role] = member
            except Exception as err:
                pass

        Logger.info(f"Successfully get {len(self.family_members)}/{len(self.family_member_ids)} member instances")

        if IS_CLOUD: # 'Cause someone complained
            for member in self.family_members:
                member_role = self.family_member_data_map[member.id]["role"]
                await member.send(f"Hi {member.mention}, member **{member_role}** of the family!")

    async def report_to_owner(self, issue_text: str):
        if self.bot:
            await self.bot.report_to_owner(issue_text)

    # --- Member Helpers ---
    def get_role_display_name_map(self) -> dict[str, dict[str, str]]:
        """Get the mapping of family role and member display name"""
        self.member_id_role_name_map: dict[int, str] = {}
        for id, member_dat in self.family_member_data_map.items():
            role = member_dat["role"]
            self.member_id_role_name_map[id] = role
        
        role_display_name_map: dict[str, dict[str, str]] = {}
        
        # Update member display name
        for id, role in self.member_id_role_name_map.items():
            member = self.bot.get_user(id)
            if member:
                self.role_name_member_map[role] = member
                self.family_member_data_map[id]["display_name"] = member.display_name
        
        for role, member in self.role_name_member_map.items():
            family_member_dat = {}
            family_member_dat["name"] = member.display_name
            family_member_dat["mention"] = member.mention
            role_display_name_map[role] = family_member_dat
        return role_display_name_map

    def check_role_exists(self, role: str) -> bool:
        """Check if a role name exists"""
        return role in self.family_member_roles
    
    def get_role_member(self, role: str) -> User | Member | None:
        """Get the member by the role name, else None"""
        if self.check_role_exists(role):
            member = self.role_name_member_map.get(role)
            return member
        return None
    
    def check_member(self, user: User | Member) -> bool:
        """Check if a user is a family member"""
        return user.id in self.family_member_ids

    async def send_to_members(self, msg_text: str):
        """Send to all the family members"""
        for member in self.family_members:
            await member.send(msg_text)

    async def add_member(self, interaction: Interaction, user: User | Member, role: str, inviter: User | Member) -> MemberData | None:
        """Add member API"""
        if user.id in self.family_member_ids:
            return None

        # Inviter
        inviter_dat = self.get_member_data_by_id(inviter)
        if inviter_dat:
            inviter_role = inviter_dat["role"]
            inviter_text = f"{inviter.mention} AKA **{inviter_role}**"
        else:
            inviter_text = f"{inviter.mention}"
        
        # Prepare member data
        member_dat: MemberData = {}
        member_dat["id"] = user.id
        member_dat["name"] = user.name
        member_dat["role"] = role
        member_dat["display_name"] = user.display_name
        member_dat["joined_time"] = str(interaction.created_at)

        await self.send_to_members(
            f"User **{user.display_name}({user.name})** has joined to family as the role **{role}**, by the invitation of {inviter_text}! Welcome!"
        )
        self.family_member_datas.append(member_dat)
        self.family_member_data_map[user.id] = member_dat
        self.family_member_ids.append(user.id)
        self.family_member_names.append(user.name)
        self.family_member_roles.append(role)
        self.family_members.append(user)
        self.role_name_member_map[role] = user
        await user.send(f"Welcome to the family, {user.mention}! You have joined as the role **{role}** by the invitation of {inviter_text}!")

        log_msg = f"User {user.display_name}({user.name}) has joined the family as the role {role}"
        Logger.info(log_msg)
        await self.report_to_owner(log_msg)

        # Save to spreadsheet
        member_dat_to_save = member_dat.copy()
        member_dat_to_save["id"] = str(member_dat_to_save["id"])
        member_row = [val for key, val in member_dat_to_save.items()]
        sheet = await self.get_member_work_sheet()
        if not sheet:
            warn_msg = f"Error getting member worksheet, cannot save member: {member_dat}"
            Logger.warning(warn_msg)
            await self.report_to_owner(warn_msg)
            return member_dat
        Logger.info(f"Got member worksheet, saving member {user.display_name}({user.name})...")
        await self.spread_manager.sheet_append_row(sheet, member_row)
        Logger.info("Saved!")

        return member_dat

    def get_member_data_by_id(self, id: int) -> MemberData | None:
        """
        for member_dat in self.family_member_datas:
            if member_dat["id"] == id:
                return member_dat.copy()
        """
        if id in self.family_member_data_map:
            member_dat = self.family_member_data_map[id]
            return member_dat.copy()
        return None
    
    # --- Notes ---
    async def read_all_notes_from_spread(self) -> list[dict[str, str]]:
        """Read all notes from spread and return the spread rows"""
        sheet = await self.get_notes_work_sheet()
        if not sheet:
            return []
        
        notes_dat = await self.spread_manager.sheet_get_all_records(sheet)
        
        return notes_dat
    
    async def save_all_notes_to_spread(self) -> bool:
        """Save all the notes data to spread"""
        # Check if notes is updated
        if not self.notes_updated:
            Logger.info("Nothing changed in notes, don't save to spread")
            return False
        Logger.info("Notes updated, saving to spread:")
        
        sheet = await self.get_notes_work_sheet()
        headers = ["name", "content"]
        
        # Prepare all current grocery rows
        rows: list[list] = []
        for note in self.notes:
            note_row = [val for key, val in note.items()]
            rows.append(note_row)
            
        # Overwrite worksheet with current state, automatically clearing deleted items
        await self.spread_manager.sheet_overwrite_all(sheet, headers, rows)
        
        # Notes updated
        self.notes_updated = False
        
        return True
    
    def add_note(self, name: str, content: str) -> dict[str, str]:
        note = {"name": name, "content": content}
        self.notes.append(note)
        
        # Notes updated
        self.notes_updated = True
        
        return note
    
    def edit_last_note(self, name: str = "", content: str = "") -> tuple[bool, dict[str, str] | None]:
        """Edit the last note of the note array

        Args:
            name (str, optional): Name. Defaults to "".
            content (str, optional): Content. Defaults to "".

        Returns:
            succeed (bool): True if notes is not empty and the last note is updated
            note (dict | None): The previous note, is None if there is no previous note
        """
        if not self.notes:
            return (False, None)
        
        last_note = self.notes[-1]
        if not name:
            name = last_note["name"]
        if not content:
            content = last_note["content"]
        note = {"name": name, "content": content}
        
        # Notes updated
        updated = last_note != note
        if updated:
            self.notes_updated = True
            
        # Replace the last note
        if updated:
            self.notes[-1] = note
        
        return (updated, last_note)
    
    # --- Groceries ---    
    async def read_all_grocery_from_spread(self) -> list[Grocery]:
        """Read all grocery from spread and return the spread rows"""
        sheet = await self.get_grocery_work_sheet()
        if not sheet:
            return []
        
        grocery_dats = await self.spread_manager.sheet_get_all_records(sheet)
        
        return grocery_dats
    
    async def save_all_grocery_to_spread(self) -> bool:
        """Save all the grocery data to spread"""
        # Check if grocery is updated
        if not self.grocery_updated:
            Logger.info("Nothing changed in grocery, don't save to spread")
            return False
        Logger.info("Grocery updated, saving to spread:")
        
        sheet = await self.get_grocery_work_sheet()
        headers = typed_dict_get_keys(Grocery)
        
        # Prepare all current grocery rows
        rows: list[list] = []
        for name, grocery in self.grocery_dict.items():
            grocery_row = [val for key, val in grocery.items()]
            rows.append(grocery_row)
            
        # Overwrite worksheet with current state, automatically clearing deleted items
        await self.spread_manager.sheet_overwrite_all(sheet, headers, rows)
        
        # Grocery updated
        self.grocery_updated = False
        
        return True
    
    def add_or_use_item(self, item_name: str, amount: int, unit: str = "", user_name: str = "") -> tuple[bool, int]:
        """Add or use item, returns succeed or not and the final amount"""
        total_amount = self.grocery_dict[item_name]["amount"]
        succeed = (amount <= total_amount) or (amount >= 0)

        if not succeed:
            return (succeed, amount)

        self.grocery_dict[item_name]["amount"] += amount
        
        # prev unit and user name
        prev_unit = self.grocery_dict[item_name]["unit"]
        prev_user_name = self.grocery_dict[item_name]["last_recorded_by"]
        
        # Set unit and user name
        if unit:
            self.grocery_dict[item_name]["unit"] = unit
        if user_name:
            self.grocery_dict[item_name]["last_recorded_by"] = user_name
        
        # Item name is null
        if self.grocery_dict[item_name]["item_name"] != item_name:
            self.grocery_dict[item_name]["item_name"] = item_name
        
        final_amount = self.grocery_dict[item_name]["amount"]
        
        # Grocery updated
        updated = succeed and (amount != 0 or unit != prev_unit or user_name != prev_user_name)
        if updated:
            self.grocery_updated = True
        
        return (succeed, final_amount)
    
    def clear_item(self, item_name: str, user_name: str = "") -> tuple[bool, int]:
        """
        Clear the amount of a item, returns succeed or not and the previous amount
        
        Returns:
            succeed (bool): is True only if previous_amount is at least 1
            previous_amount (int): is -1 if the item is not in the groceries data
        """
        previous_amount = -1
        succeed = False
        if item_name in self.grocery_dict:
            previous_amount = self.grocery_dict[item_name]["amount"]
            if previous_amount >= 1:
                self.grocery_dict[item_name]["amount"] = 0
                self.grocery_dict[item_name]["last_recorded_by"] = user_name
                succeed = True
        
        # Grocery updated
        updated = succeed
        if updated:
            self.grocery_updated = True
        
        return (succeed, previous_amount)
    
    def delete_item(self, item_name: str, user_name: str = "") -> tuple[bool, int]:
        """
        Delete an item completely from the groceries data, returns succeed or not and the previous amount

        Returns:
            succeed (bool): is True only if the item exist in the groceries data
            previous_amount (int): is -1 if the item is not in the groceries data
        """
        previous_amount = -1
        succeed = False
        if item_name in self.grocery_dict:
            previous_amount = self.grocery_dict[item_name]["amount"]
            del self.grocery_dict[item_name]
            succeed = True
        
        # Grocery updated
        updated = succeed
        if updated:
            self.grocery_updated = True
        
        return (succeed, previous_amount)
    
    # --- Agent channel ---
    async def set_agent_target_channel(self, guild_id: str, channel_id: str):
        if not self.agent_channel_id_map.get(guild_id):
            sheet = await self.get_channel_work_sheet()
            row = [str(guild_id), str(channel_id)]
            await self.spread_manager.sheet_append_row(sheet, row)
            self.agent_channel_id_map[guild_id] = channel_id
            Logger.info(f"Agent channel in guild {guild_id} has been set to {channel_id}")
        else:
            pass
    
    def message_in_agent_channel(self, message: discord.Message) -> bool:
        guild = message.guild
        if not guild:
            return False
        
        guild_id = guild.id
        channel = message.channel
        channel_id = channel.id
        
        agent_channel_id = self.agent_channel_id_map.get(guild_id)
        if agent_channel_id:
            if channel_id == agent_channel_id:
                return True
        return False
    
    def interact_in_agent_channel(self, interaction: discord.Interaction) -> bool:
        guild = interaction.guild
        if not guild:
            return False
        
        guild_id = guild.id
        channel = interaction.channel
        channel_id = channel.id
        
        agent_channel_id = self.agent_channel_id_map.get(guild_id)
        if agent_channel_id:
            if channel_id == agent_channel_id:
                return True
        return False

    # --- Generate code helper ---
    @staticmethod
    def gen_code() -> str:
        lenth = random.randint(30, 50)
        rands: list[int] = []
        
        for _ in range(lenth):
            rand = random.randint(33, 126)
            rands.append(rand)
        
        code = "".join([chr(r) for r in rands])
        
        Logger.info(f"[FAMILY INVITE] Generated Code: {code}")
        return code
    
    # --- Spread Helpers ---
    def sync_get_or_create_gemini_worksheet(self, worksheet_name: str, headers: list[str]) -> Worksheet:
        """Get or create gemini worksheet (sync)"""
        if not self.spread_manager.client:
            return None
        
        return self.spread_manager.sync_get_or_create_worksheet(self.gemini_spreadsheet_name, worksheet_name, headers)
        
    async def get_or_create_gemini_worksheet(self, worksheet_name: str, headers: list[str]) -> Worksheet:
        """Get or create gemini worksheet"""
        if not self.spread_manager.client:
            return None
        
        return await self.spread_manager.get_or_create_worksheet(self.gemini_spreadsheet_name, worksheet_name, headers)
    
    def sync_get_or_create_worksheet(self, worksheet_name: str, headers: list[str]) -> Worksheet:
        """Get or create a worksheet (sync)"""
        if not self.spread_manager.client:
            return None
        
        return self.spread_manager.sync_get_or_create_worksheet(self.family_spreadsheet_name, worksheet_name, headers)
    
    async def get_or_create_worksheet(self, worksheet_name: str, headers: list[str]) -> Worksheet:
        """Get or create worksheet"""
        if not self.spread_manager.client:
            return None
        
        return await self.spread_manager.get_or_create_worksheet(self.family_spreadsheet_name, worksheet_name, headers)
    
    # -- Agent channel map --
    def sync_get_channel_work_sheet(self) -> Worksheet:
        worksheet_name = "agent_channel_map"
        headers = ["guild_id", "channel_id"]
        return self.sync_get_or_create_gemini_worksheet(worksheet_name, headers)
        
    async def get_channel_work_sheet(self) -> Worksheet:
        worksheet_name = "agent_channel_map"
        headers = ["guild_id", "channel_id"]
        return await self.get_or_create_gemini_worksheet(worksheet_name, headers)
    
    # -- Notes --
    def sync_get_notes_work_sheet(self) -> Worksheet:
        worksheet_name = "notes-data"
        headers = ["name", "content"]
        return self.sync_get_or_create_worksheet(worksheet_name, headers)
        
    async def get_notes_work_sheet(self) -> Worksheet:
        worksheet_name = "notes-data"
        headers = ["name", "content"]
        return await self.get_or_create_worksheet(worksheet_name, headers)
    
    # -- Groceries --
    def sync_get_grocery_work_sheet(self) -> Worksheet:
        worksheet_name = "groceries-data"
        headers = typed_dict_get_keys(Grocery)
        return self.sync_get_or_create_worksheet(worksheet_name, headers)
    
    async def get_grocery_work_sheet(self) -> Worksheet:
        worksheet_name = "groceries-data"
        headers = typed_dict_get_keys(Grocery)
        return await self.get_or_create_worksheet(worksheet_name, headers)
    
    # -- Family Members --
    def sync_get_member_work_sheet(self) -> Worksheet:
        worksheet_name = "family-members-data"
        headers = typed_dict_get_keys(MemberData)
        return self.sync_get_or_create_worksheet(worksheet_name, headers)
            
    async def get_member_work_sheet(self) -> Worksheet:
        worksheet_name = "family-members-data"
        headers = typed_dict_get_keys(MemberData)
        return await self.get_or_create_worksheet(worksheet_name, headers)
