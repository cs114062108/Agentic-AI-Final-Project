"""Discord authorization and channel checks for the one configured household."""
from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from src.life_store import LifeError

from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from src.core.bot_engine import BotEngine


async def manager_allowed(bot: BotEngine, manager, interaction: discord.Interaction):
    if not manager.in_household(interaction.guild_id):
        return False
    if interaction.user.guild_permissions.manage_guild:
        return True
    return await bot.is_owner(interaction.user)


async def require_manager(bot: BotEngine, manager, interaction: discord.Inter):
    if not await manager_allowed(bot, manager, interaction):
        raise LifeError('僅家庭伺服器中具備「管理伺服器」權限者或 Bot 擁有者可以操作。')

async def check_channel(bot: BotEngine, manager, guild: discord.Guild, channel):
    if not manager.in_household(guild.id) or not isinstance(channel, discord.TextChannel):
        raise LifeError('請選擇家庭伺服器內的文字頻道。')
    if channel.guild.id != guild.id:
        raise LifeError('頻道必須屬於家庭伺服器。')
    bot_member = guild.me or await guild.fetch_member(bot.user.id)
    permissions = channel.permissions_for(bot_member)
    required = ('view_channel', 'send_messages', 'read_message_history', 'embed_links')
    missing = [name for name in required if not getattr(permissions, name)]
    if missing:
        raise LifeError('Bot 在此頻道缺少權限：' + ', '.join(missing))
    return channel


class HouseholdCommandTree(app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction):
        from src.core.services import family_manager
        in_dm = (interaction.guild is None)
        allowed = family_manager.in_household(interaction.guild_id) or in_dm
        name = (interaction.data or {}).get('name', '')
        data_commands = {
            'check_groceries', 'add_grocery', 'delete_grocery', 'save_groceries',
            'get_chat_history', 'save_chat_histories',
        }
        if allowed and (name.startswith('life_') or name in data_commands):
            allowed = family_manager.check_member(interaction.user)
        if allowed:
            return True
        # Autocomplete responses have a different response type.
        if interaction.type == discord.InteractionType.autocomplete:
            await interaction.response.autocomplete([])
        else:
            await interaction.response.send_message('請在設定的家庭伺服器以有效家庭成員身分使用此指令。', ephemeral=True)
        return False
