from __future__ import annotations

import discord
from discord.ext import commands
from discord import app_commands

# Command Type
from typing import Union, Optional, Literal, TypeAlias
from discord.app_commands import Command, AppCommand, ContextMenu, Group

CommandType: TypeAlias = Union[Command, Group, ContextMenu, AppCommand]

# Use resource_manager to get app command ids
from src.core.services import resource_manager

# API
from src.data.api import *
# Logger
from src.utils import Logger
# Helper
from src.utils import helper

class Help(commands.Cog):
    bot: commands.Bot
    # commands
    cmd_ids: dict[str, str]
    all_commands: list[CommandType]
    categories: dict[str, list[str]]
    
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Used to cache remote command IDs, avoiding the need to crawl the API for every help request, thus avoiding rate limits
        self.cmd_ids: dict[str, str] = {}
        self.all_commands = []
        self.categories: dict[str, list[str]] = {}

    async def get_command_ids(self):
        """Fetch currently synced command IDs from resource_manager"""
        try:
            # fetch_commands will return a List[AppCommand]
            # Only these items have genuine IDs
            synced_commands = await resource_manager.get_app_commands()
            
            self.cmd_ids = {cmd.name: str(cmd.id) for cmd in synced_commands}
            #Logger.info(f"Command id cache updated: {len(self.cmd_ids)} commands found.")
        except Exception as e:
            Logger.warning(f"Failed to fetch remote command IDs: {e}")
    
    async def get_command_categories(self, filter: Literal["None", "Family Member Only"] = "None") -> dict[str, list[str]]:
        """Get command category cache"""
        if self.all_commands and self.categories and filter == "None":
            return self.categories
        
        # Get from resource_manager
        await self.get_command_ids()
        
        # 1. Retrieve all global commands
        # These are the commands synchronized to Discord via tree.sync()
        if not self.all_commands:
            if not IS_CLOUD:
                #all_commands = self.bot.tree.get_commands(guild=GUILD)
                self.all_commands = [command for command in self.bot.tree.walk_commands() if not isinstance(command, Group)]
            else:
                self.all_commands = [command for command in self.bot.tree.walk_commands() if not isinstance(command, Group)]
        
        # 2. Create a dictionary to store the categorized commands: {Cog name: [command list]}
        categories: dict[str, list[str]] = {}

        for cmd in self.all_commands:
            # Filter
            if filter != "None":
                cont = False
                match (filter):
                    case "Family Member Only":
                        if not helper.is_family_member_only(cmd):
                            cont = True
                if cont:
                    continue
            
            # Get the name of Cog
            # cmd.binding usually points to a Cog instance.
            cog_name = "No category"
            if hasattr(cmd, "binding") and cmd.binding:
                cog_name: str = cmd.binding.__class__.__name__
                cog_name = cog_name.replace("Cog", "").replace("cog", "")
            
            # Try comparing IDs from the cache
            cmd_id = self.cmd_ids.get(cmd.qualified_name.split()[0])
            display_name = cmd.qualified_name
            
            # Formatted link syntax: </name:id>
            if cmd_id:
                # ID found successfully, displayed as a blue link
                cmd_mention = f"</{display_name}:{cmd_id}>"
            else:
                # ID not found (maybe it was just synced and hasn't been captured yet), showing as a regular code block.
                cmd_mention = f"`/{display_name}`"
                Logger.info(f"Failed to get ID of command {cmd.name}")
            
            if hasattr(cmd, "description"):
                cmd_entry = f"{cmd_mention}: {cmd.description}"
            else: # No description, may be context menu
                cmd_mention = f"`/{display_name}`"
                cmd_entry = f"{cmd_mention}: (no description available)"

            if cog_name not in categories:
                categories[cog_name] = []
            categories[cog_name].append(cmd_entry)
        
        if filter == "None":
            self.categories = categories
        
        return categories
    
    def _create_base_embed(self, category_filter: Optional[str] = None, filter: str = "None") -> discord.Embed:
        """Create the base structure for the Embed."""
        partial = "part of " if category_filter else ""
        filter_str = f"`{filter}` " if filter != "None" else ""
        embed = discord.Embed(
            title="LifeTogether · 進階指令一覽",
            description=f"日常使用請直接開啟 {resource_manager.get_app_command_mention_by_name("life")}，按鈕和表單會帶你完成。以下保留進階指令。",
            color=0x3498db
        )
        bot_user = self.bot.user
        if bot_user and bot_user.avatar:
            embed.set_thumbnail(url=bot_user.avatar.url)
        if bot_user:
            embed.set_author(name=bot_user.display_name, icon_url=bot_user.display_avatar)
        return embed
    
    def _chunk_category_entries(self, cmd_list: list[str], max_len: int = 950) -> list[str]:
        """
        Chunk command entries inside a single category into strings under max_len 
        characters (default 950 to leave safety margin), preventing Field Value from exceeding 1024 limit.
        """
        chunks = []
        current_chunk = []
        current_length = 0

        for entry in cmd_list:
            # Entry length + newline character length
            entry_len = len(entry) + 1
            if current_length + entry_len > max_len:
                chunks.append("\n".join(current_chunk))
                current_chunk = [entry]
                current_length = entry_len
            else:
                current_chunk.append(entry)
                current_length += entry_len
        
        if current_chunk:
            chunks.append("\n".join(current_chunk))
            
        return chunks
    
    async def category_autocomplete(
        self, 
        interaction: discord.Interaction, 
        current: str
    ) -> list[app_commands.Choice[str]]:
        #cat_list = ["AppleCog", "BananaCog", "CarotCog", "DumplingCog", "EggCog", "FeastCog", "GrapeCog"]
        cat_list: list[str] = []
        
        # Get command cache
        if (not self.all_commands) or (not self.categories):
            await self.get_command_categories()
        
        for cat_name in self.categories:
            cat_list.append(cat_name)
        
        # Filter the list based on what the user has typed so far (current)
        return [
            app_commands.Choice(name=cat, value=cat)
            for cat in cat_list if current.lower() in cat.lower()
        ][:25] # Always slice to 25!
    
    @app_commands.command(name="help", description="生活面板與新手說明；可指定分類查看進階指令")
    @app_commands.describe(category="The category of commands",
                           filter="Filter of commands")
    @app_commands.autocomplete(category=category_autocomplete)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @helper.maybe_guilds
    async def help(self, interaction: discord.Interaction, category: Optional[str] = None,
                   filter: Literal["None", "Family Member Only"] = "None"):
        """
        Displays categorized commands.
        If a command ID is in cache, it uses the clickable mention format </name:id>.
        Handles single category length & total embed length limits safely.
        """
        if category is None and filter == "None":
            ephmeral = True
            from src.life_ui import open_home, failure
            try:
                return await open_home(self.bot, interaction)
            except Exception as error:
                return await failure(interaction, error)
        else:
            ephmeral = False
        
        # Acknowledge that a message should be sent later (ignore the default 3 seconds)
        await interaction.response.defer(ephemeral=ephmeral)
        categories = await self.get_command_categories(filter)
        
        # Establishing the Embeds
        embeds: list[discord.Embed] = []
        current_embed = self._create_base_embed(category, filter)
        
        # Calculate current Embed base character count (title + description)
        current_char_count = len(current_embed.title or "") + len(current_embed.description or "")
        
        cat_cmd_count = 0
        
        # 3. Add the categorized data to the Embed Field
        for cat_name, cmd_list in categories.items():
            # A spefic category
            if category and (cat_name != category):
                continue

            cat_cmd_count += len(cmd_list)

            # 1. Chunk entries per category to prevent field length overflow
            val_chunks = self._chunk_category_entries(cmd_list, max_len=950)

            for idx, chunk_value in enumerate(val_chunks):
                field_name = cat_name if idx == 0 else f"{cat_name} (Cont.)"
                field_len = len(field_name) + len(chunk_value)

                # 2. Check if Discord single Embed limits are exceeded (max 25 fields or total chars near 5500)
                if len(current_embed.fields) >= 24 or (current_char_count + field_len > 5500):
                    embeds.append(current_embed)
                    current_embed = self._create_base_embed(category, filter)
                    current_char_count = len(current_embed.title or "") + len(current_embed.description or "")

                current_embed.add_field(
                    name=field_name,
                    value=chunk_value,
                    inline=False
                )
                current_char_count += field_len

        # Append the remaining current embed to list
        if current_embed.fields or not embeds:
            embeds.append(current_embed)

        # Configure page numbering and footer info
        cmd_count = len(self.all_commands)
        count_text = f"{cat_cmd_count}/{cmd_count}" if category or filter != "None" else f"{cmd_count}"
        total_pages = len(embeds)

        for i, emb in enumerate(embeds):
            page_info = f" | Page {i+1}/{total_pages}" if total_pages > 1 else ""
            emb.set_footer(
                text=f"查詢者：{interaction.user.display_name} · 共 {count_text} 個指令{page_info}",
                icon_url=interaction.user.display_avatar.url
            )

        # Send all chunked embeds at once (Discord supports sending up to 10 embeds per message)
        await interaction.followup.send(embeds=embeds[:10], ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Help(bot))