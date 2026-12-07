from __future__ import annotations
import discord

from discord import Interaction, Message
from typing import Any, override

from discord import ui

# API
from src.data.api import *
# Logger
from src.utils import Logger

class AutoDisableView(ui.View):
    value: bool | None
    
    interact: Interaction # initial interaction
    message: Message | None # the message that the view is in
    
    def __init__(self, interact: Interaction | None = None, message: Message | None = None, timeout: float | None = 180):
        super().__init__(timeout=timeout)
        self.interact = interact
        self.message = message
        
    async def send(self, content: Any | None = None, ephemeral: bool = False):
        """
        Make the view send itself and store the message
        Interaction must not be responded before
        """
        if not self.interact: 
            return
        
        interaction = self.interact
        if not interaction.response.is_done():
            """
            callback_response = await interaction.response.send_message(content, view=self, ephemeral=ephemeral)
            if not self.message:
                try:
                    self.message = await interaction.channel.fetch_message(callback_response.message_id)
                    Logger.info("Found message")
                except discord.NotFound:
                    Logger.info("Message not found.")
                except discord.Forbidden:
                    Logger.info("I don't have permission to read that channel.")
            if self.message:
                await self.message.add_reaction("✅")
            """
            await interaction.response.send_message(content, view=self, ephemeral=ephemeral)
        else:
            await interaction.followup.send("Interaction has been responded, cannot send view properly", ephemeral=True)
    
    async def on_timeout(self):
        Logger.info(f"{self.__class__.__name__} view timeout")
        await self.disable_all()
        
    async def disable_all(self):
        # Disable all buttons
        Logger.info("Disable view items")
        for item in self.children:
            if isinstance(item, ui.Button):
                item.disabled = True
            elif isinstance(item, ui.Select):
                item.disabled = True
        
        # Update the message to show the buttons are now disabled
        """
        if self.message:
            #await self.message.edit(view=self)
            await self.message.clear_reaction("✅")
            #await self.message.reply("View timeout")
        """
        
        # edit message and deal with not found
        try:
            if not self.message:
                interaction = self.interact
                await interaction.edit_original_response(view=self)
            else:
                await self.message.edit(view=self)
        except Exception as error:
            Logger.warning("Auto disable error editing original message")
            Logger.warning(type(error))
            Logger.warning(error)
    
    @override
    async def stop(self): # or else it will never timeout
        super().stop()
        Logger.info(f"{self.__class__.__name__} view stopped")
        await self.disable_all()
