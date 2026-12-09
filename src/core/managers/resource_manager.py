from __future__ import annotations

import discord as dc
from discord.ext import commands
from discord import app_commands

from discord.ext.commands import Bot
from discord.app_commands import AppCommand

# Load
from src.utils import loader

# API
from src.data.api import *
# Logger
from src.utils import Logger

class ResourceManager:
    """
    Make sure you are not loading the resource twice
    If the resource is already loaded, you can use the loaded image instead of loading it again.
    """
    _images: dict[str, dc.File]
    _sounds: dict[str, dc.FFmpegPCMAudio]
    _emojis: dict[str, dc.Emoji]
    # -- Bot emojis, stickers, sounds, etc --
    bot: Bot | None
    bot_emojis: list[dc.Emoji]
    bot_emojis_got: bool = False
    # -- App commands --
    _synced_commands: list[AppCommand]
    
    def __init__(self) -> None:
        self._images = {}
        self._sounds = {}
        self._emojis = {}
        # -- Bot emojis, stickers, sounds, etc --
        self.bot: Bot | None = None
        self.bot_emojis: list[dc.Emoji] = []
        self.bot_emojis_got: bool = False
        # -- App commands --
        self._synced_commands: list[AppCommand] = []
    
    def pass_bot(self, bot: Bot):
        """Pass the bot to resource_manager"""
        self.bot = bot
        if self.bot is not None:
            Logger.info(f"Bot {self.bot.__class__.__name__} passed to resource_manager")
        else:
            Logger.warning("Error passing bot")
    
    # -- Get app command by name --
    def get_app_command_by_name(self, name: str) -> AppCommand | None:
        for command in self._synced_commands:
            if command.name == name:
                return command
        return None
    
    def get_app_command_mention_by_name(self, name: str) -> str:
        command = self.get_app_command_by_name(name)
        if command is not None:
            return f"</{command.name}:{command.id}>"
        else:
            return f"`/{name}`"
    
    # -- Fetch app commands --
    async def fetch_app_commands(self) -> list[AppCommand]:
        """Fetch currently synced command IDs from Discord API."""
        if isinstance(self.bot, Bot) and self.bot:
            Logger.info("Resource manager ready to fetch app commands")
        else:
            Logger.warning("Bot is not Bot")
            return []
        
        # fetch_commands will return a List[AppCommand]
        # Only these items have genuine IDs
        test_global_on_local = True
        # Fetching global commands
        self._synced_commands = await self.bot.tree.fetch_commands()
        
        Logger.info(f"Resource manager app command cache updated: {len(self._synced_commands)} commands found.")
        
        return self._synced_commands
    # -- Fetch app commands --
    
    async def get_app_commands(self) -> list[AppCommand]:
        """API to get app commands"""
        if not self._synced_commands:
            await self.fetch_app_commands()
            Logger.info(f"Command id cache updated: {len(self._synced_commands)} commands found.")
        return self._synced_commands
    
    # -- Load emoji --
    async def get_bot_emojis(self) -> list[dc.Emoji]:
        """Get all of bot's emojis"""
        if self.bot_emojis_got:
            Logger.info("Bot emojis already got!")
            return self.bot_emojis
        
        if isinstance(self.bot, Bot):
            Logger.info("Getting all of bot's emojis")
            self.bot_emojis = await self.bot.fetch_application_emojis() or []
            Logger.info("Got all bot's emojis")
            self.bot_emojis_got = True
        else:
            Logger.warning("Bot is not Bot")
        
        return self.bot_emojis
    
    async def get_bot_emoji(self, emoji_name: str) -> dc.Emoji | None:
        await self.get_bot_emojis()
        Logger.info(f"Getting emoji: {emoji_name}")
        bot_emoji = None
        for emoji in self.bot_emojis:
            if emoji.name == emoji_name:
                bot_emoji = emoji
                Logger.info(f"Got emoji: {emoji_name}")
                break
        else:
            Logger.warning(f"Failed getting emoji: {emoji_name}")
        return bot_emoji
    # --= Load emoji --
    
    async def get_emoji(self, emoji_name: str) -> dc.Emoji | None:
        """API to get emoji async"""
        if emoji_name not in self._emojis:
            emoji = await self.get_bot_emoji(emoji_name)
            if emoji:
                self._emojis[emoji_name] = emoji
            else:
                return None
        #Logger.info(f"Emoji already loaded: {emoji_name}")
        return self._emojis[emoji_name]
    
    def get_image(self, path: str) -> dc.File | None: # Will not work twice cause dc.File will be closed
        """Get image"""
        if path not in self._images:
            image = loader.load_image(path)
            if image:
                self._images[path] = image
            else:
                return None
        Logger.info(f"Image already loaded: {path}")
        return self._images[path]
    
    def clear(self) -> None:
        """Clear all cached assets (useful when switching levels)."""
        self._images.clear()
        self._sounds.clear()
    