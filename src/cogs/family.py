from __future__ import annotations

import discord
from discord.ext import commands, tasks
from discord import app_commands
from typing import Optional, Literal

import json

# Time counting
import time

# Family
from src.core.services import spread_manager, family_manager
from src.utils import MemberData

# View
from src.interface import CodeEnterView, InteractDeferCodeEnterView

# API
from src.data.api import *
# Logger
from src.utils import Logger
# Helper
from src.utils import helper

class FamilyCog(commands.Cog):
    bot: commands.Bot

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        
        # -- Start Background Tasks --
        self.save_groceries_task.start()

    # --- Background tasks ---
    def cog_unload(self):
        # Stop the tasks if the Cog is unloaded to prevent memory leaks
        self.save_groceries_task.cancel()
    
    @tasks.loop(minutes=5.0)
    async def save_groceries_task(self):
        # Check if grocery is updated
        if not family_manager.grocery_updated:
            return
        
        saved = False
        succeed = False
        try:
            Logger.info("[Grocery Task] Groceries updated, auto saving to spread:")
            saved = await family_manager.save_all_grocery_to_spread()
            succeed = True
        except Exception as error:
            Logger.warning(f"[Grocery Task] Error saving grocery to spread: {error}")
            Logger.warning(f"{error.__class__.__name__}: {error}")
        
        if succeed:
            if saved:
                Logger.info("[Grocery Task] Grocery succeeded saved to spread!")
            else:
                Logger.info("[Grocery Task] Already up to date, nothing to be saved!")
        else:
            Logger.warning("[Grocery Task] Failed to save grocery to spread!")
    
    @save_groceries_task.before_loop
    async def before_save_groceries_task(self):
        # Very important: Wait until the bot is logged in before starting
        Logger.info("[Grocery Task] Grocery task waiting for ready!")
        await self.bot.wait_until_ready()
        Logger.info("[Grocery Task] Ready for grocery task!")
    
    # -- Groceries --
    #@helper.family_member_only
    @app_commands.command(name="check_groceries", description="Check all the groceries the AI Agent recorded")
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @helper.maybe_guilds
    async def check_groceries(self, interaction: discord.Interaction):
        in_guild = interaction.guild is not None
        is_agent_channel = in_guild and family_manager.interact_in_agent_channel(interaction) or True
        ephemeral = in_guild and (not is_agent_channel)
        await interaction.response.defer(ephemeral=ephemeral)

        # Check owner or family member
        is_owner = await self.bot.is_owner(interaction.user)
        is_member = family_manager.check_member(interaction.user) or True
        if not (is_owner or is_member):
            await interaction.followup.send("No, you are not a family member or my owner!")
            return

        groceries_dict = family_manager.grocery_dict
        groceries_dict_text = json.dumps(groceries_dict, indent=2, ensure_ascii=False)
        output_text = "All groceries recorded by Gemini AI:\n"
        output_text += f"```json\n{groceries_dict_text}\n```"
        await interaction.followup.send(output_text)

    async def item_name_auto_complete(self, interaction: discord.Interaction, current: str):
        # Filter the list based on what the user has typed so far (current)
        return [
            app_commands.Choice(name=item_name, value=item_name)
            for item_name in family_manager.grocery_dict.keys() if current.lower() in item_name.lower()
        ][:25] # Always slice to 25!
    
    @helper.family_member_only
    @app_commands.command(name="add_grocery", description="Add or remove specific amount of a grocery item from the data")
    @app_commands.describe(item_name="The name of the item", amount="The amount of the item", unit="Optional, the unit of the item")
    @app_commands.autocomplete(item_name=item_name_auto_complete)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @helper.maybe_guilds
    async def add_grocery(self, interaction: discord.Interaction, item_name: str, amount: int,
                          unit: Optional[str] = None):
        in_guild = interaction.guild is not None
        is_agent_channel = in_guild and family_manager.interact_in_agent_channel(interaction) or True
        ephemeral = in_guild and (not is_agent_channel)
        await interaction.response.defer(ephemeral=ephemeral)

        # Check owner or family member
        is_owner = await self.bot.is_owner(interaction.user)
        is_member = family_manager.check_member(interaction.user)
        if not (is_owner or is_member):
            await interaction.followup.send("No, you are not a family member or my owner!")
            return
        
        update_time = str(interaction.created_at)
        member = interaction.user
        member_role = member.display_name
        if is_member:
            member_dat = family_manager.get_member_data_by_id(member.id)
            member_role = member_dat["role"]
        amount = float(amount) # To simulate that it is the AI Agent that added it
        succeed, final_amount = family_manager.add_or_use_item(item_name, amount, user_name=member_role, unit=unit)
        await interaction.followup.send(f"{'Succeeded' if succeed else 'Failed'}, the final amount of '{item_name}' is {final_amount}")
    
    @helper.family_member_only
    @app_commands.command(name="delete_grocery", description="Delete a grocery completely from the data")
    @app_commands.describe(item_name="The name of the item")
    @app_commands.autocomplete(item_name=item_name_auto_complete)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @helper.maybe_guilds
    async def delete_grocery(self, interaction: discord.Interaction, item_name: str):
        in_guild = interaction.guild is not None
        is_agent_channel = in_guild and family_manager.interact_in_agent_channel(interaction) or True
        ephemeral = in_guild and (not is_agent_channel)
        await interaction.response.defer(ephemeral=ephemeral)
        
        # Check owner or family member
        is_owner = await self.bot.is_owner(interaction.user)
        is_member = family_manager.check_member(interaction.user)
        if not (is_owner or is_member):
            await interaction.followup.send("No, you are not a family member or my owner!")
            return
        
        update_time = str(interaction.created_at)
        member = interaction.user
        member_role = member.display_name
        if is_member:
            member_dat = family_manager.get_member_data_by_id(member.id)
            member_role = member_dat["role"]
        
        succeed, prev_amount = family_manager.delete_item(item_name, user_name=member_role)
        if succeed:
            await interaction.followup.send(f"Succeeded, you ({member_role}) have removed the previous {prev_amount} '{item_name}' from the data!")
        else:
            await interaction.followup.send(f"Failed, the item '{item_name}' does not exist!")
    
    @helper.family_member_only
    @app_commands.command(name="save_groceries", description="Save all the groceries to spreadsheet")
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @helper.maybe_guilds
    async def save_groceries_to_spread(self, interaction: discord.Interaction):
        in_guild = interaction.guild is not None
        is_agent_channel = in_guild and family_manager.interact_in_agent_channel(interaction) or True
        ephemeral = in_guild and (not is_agent_channel)
        await interaction.response.defer(ephemeral=ephemeral)
        
        # Check owner or family member
        is_owner = await self.bot.is_owner(interaction.user)
        is_member = family_manager.check_member(interaction.user)
        if not (is_owner or is_member):
            await interaction.followup.send("No, you are not a family member or my owner!")
            return
        
        saved = False
        succeed = False
        try:
            saved = await family_manager.save_all_grocery_to_spread()
            succeed = True
        except Exception as error:
            Logger.warning(f"Error saving grocery to spread: {error}")
            Logger.warning(f"{error.__class__.__name__}: {error}")
        
        if succeed:
            if saved:
                await interaction.followup.send("Grocery succeeded saved to spread!")
            else:
                await interaction.followup.send("Already up to date, nothing to be saved!")
        else:
            await interaction.followup.send("Failed to save grocery to spread!")
        

async def setup(bot: commands.Bot):
    await bot.add_cog(FamilyCog(bot))

