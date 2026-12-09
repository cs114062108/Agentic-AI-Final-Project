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
    
    # Compatibility shortcuts; the primary interface lives in /life.
    async def allowed(self, interaction: discord.Interaction, ephemeral: bool = True) -> bool:
        from src.life_ui import permitted, failure
        await interaction.response.defer(ephemeral=ephemeral)
        try:
            await permitted(self.bot, interaction)
            return True
        except Exception as error:
            await failure(interaction, error)
            return False

    @helper.family_member_only
    @app_commands.command(name="member_role_name_map", description="Get the mapping of member display names and roles")
    @app_commands.describe(show_others="Wheter you want to show others or not")
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @helper.maybe_guilds
    async def get_member_name_role_map(self, interaction: discord.Interaction,
                                       show_others: Literal["True", "False"] = "False"):
        in_guild = interaction.guild is not None
        ephemeral = in_guild and not(show_others == "True")
        if not await self.allowed(interaction, ephemeral=ephemeral):
            return

        # Check owner or family member
        requester = interaction.user
        requester_member_dat = family_manager.get_member_data_by_id(requester.id)
        requester_role = requester_member_dat.get("role") or "Owner"
        
        # Get the member role name map
        member_role_name_map = family_manager.get_role_display_name_map()
        map_str = json.dumps(member_role_name_map, indent=2, ensure_ascii=False)
        output_text = f"{requester.mention}, member **{requester_role}** of the family, here is the family role display name map:"
        output_text += f"\n\n* **Display name map:**"
        output_text += f"\n```json\n{map_str}\n```"
        datas = [{'id': str(x['id']), 'name': str(x.get('alias') or x.get('role') or x.get('display_name') or x.get('name'))} for x in family_manager.family_member_datas]
        datas_text = json.dumps(datas, indent=2, ensure_ascii=False)
        output_text += f"\n\n* **Member datas:**"
        output_text += f"\n```json\n{datas_text}\n```"
        await interaction.followup.send(output_text)
    
    async def item_name_auto_complete(self, interaction: discord.Interaction, current: str):
        if not family_manager.in_household(interaction.guild_id) or not family_manager.check_member(interaction.user):
            return []
        return [app_commands.Choice(name=n[:100], value=n[:100])
                for n in family_manager.grocery_dict if current.casefold() in n.casefold()][:25]

    @app_commands.command(name="check_groceries", description="查看共同庫存，並以按鈕補貨或記錄消耗")
    @helper.maybe_guilds
    async def check_groceries(self, interaction: discord.Interaction):
        if not await self.allowed(interaction):
            return
        from src.life_ui import ListView, send
        view = ListView(self.bot, interaction.user.id, 'stock')
        await send(interaction, embed=view.card(), view=view)

    @app_commands.command(name="add_grocery", description="調整庫存數量；日常可從生活面板操作")
    @app_commands.describe(item_name="品項名稱", amount="增加填正數，消耗填負數", unit="單位，留空沿用原單位")
    @app_commands.autocomplete(item_name=item_name_auto_complete)
    @helper.maybe_guilds
    async def add_grocery(self, interaction: discord.Interaction, item_name: str, amount: int, unit: Optional[str] = None):
        if not await self.allowed(interaction):
            return
        import asyncio
        from src.life_ui import send, failure, after_change
        from src import life_present as show
        try:
            result = await asyncio.to_thread(family_manager.life_store.execute_operation, str(interaction.user.id),
                'stock_adjust', {'item_name': item_name, 'amount': amount, 'unit': unit or ''}, 'slash:' + str(interaction.id))
            await send(interaction, embed=show.result_card(family_manager.life_store, 'stock_adjust', result))
            await after_change(self.bot, 'stock_adjust', result)
        except Exception as error:
            await failure(interaction, error)

    @app_commands.command(name="delete_grocery", description="移除庫存品項，確認後才套用")
    @app_commands.describe(item_name="要移除的品項名稱")
    @app_commands.autocomplete(item_name=item_name_auto_complete)
    @helper.maybe_guilds
    async def delete_grocery(self, interaction: discord.Interaction, item_name: str):
        if not await self.allowed(interaction):
            return
        import asyncio
        from src.life_ui import send, failure, DraftView
        from src import life_present as show
        try:
            draft = await asyncio.to_thread(family_manager.life_store.create_draft, str(interaction.user.id),
                                             'stock_delete', {'item_name': item_name})
            await send(interaction, embed=show.draft_card(family_manager.life_store, draft), view=DraftView(self.bot, draft))
        except Exception as error:
            await failure(interaction, error)

    @app_commands.command(name="save_groceries", description="將目前庫存同步到 Google 試算表")
    @helper.maybe_guilds
    async def save_groceries_to_spread(self, interaction: discord.Interaction):
        if not await self.allowed(interaction):
            return
        from src.life_ui import send
        try:
            saved = await family_manager.save_all_grocery_to_spread()
            await send(interaction, '庫存已同步到試算表。' if saved else '試算表已是最新資料。')
        except Exception as error:
            Logger.warning(f'庫存同步失敗：{type(error).__name__}')
            await send(interaction, '試算表暫時無法同步。本機庫存已保留，系統會稍後再試。')


async def setup(bot: commands.Bot):
    await bot.add_cog(FamilyCog(bot))
