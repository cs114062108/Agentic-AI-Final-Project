from __future__ import annotations
import discord

from discord import Interaction, Member, User, Guild, TextChannel
from typing import Any, override

from discord import ui
import asyncio

# API
from src.data.api import *
# Logger
from src.utils import Logger
# View
from src.interface import AutoDisableView

class CodeEnterModal(ui.Modal, title="Enter the code!"):
    # Define the text input field
    # label is the text above the box, placeholder is the ghost text inside
    description_text = ui.TextDisplay(
        content="Enter the **secret** code the bot provided"
    )
    answer = ui.TextInput(
        label="The code",
        placeholder="!@#$%^&*()_+",
        min_length=1,
        max_length=50
    )
    view: CodeEnterView
    
    def __init__(self, view: CodeEnterView):
        super().__init__()
        self.view = view
    
    async def on_submit(self, interaction: Interaction):
        # This code runs when the user clicks "Submit"
        code = self.answer.value.strip()
        await self.view.check_code_valid(interaction, code)

class CodeEnterView(AutoDisableView):
    """
    You must use its send() to send it
    """
    code: int
    user: User | Member
    channel: TextChannel | None
    
    stopped: bool
    granted: bool
    
    def __init__(self, code: int, user: User | Member, channel: TextChannel | None = None, interact: Interaction | None = None, timeout: float | None = 60):
        super().__init__(timeout=timeout, interact=interact)
        
        self.code = code
        self.user = user
        self.channel = channel
        
        self.stopped = False
        self.granted = False
    
    async def check_code_valid(self, interaction: Interaction, code: str):
        if self.stopped:
            await interaction.response.send_message("Timeout! You shall not enter anymore!")
            Logger.info("Timeout! You shall not enter anymore!")
        
        if code == self.code:
            await interaction.response.send_message("Code correct, permission granted!")
            Logger.info("Code correct!")
            self.granted = True
            await self.stop()
        else:
            await interaction.response.send_message("Sorry, code incorrect!")
            Logger.info("Code incorrect!")
    
    @override
    async def send(self, content = None):
        self.message = await self.channel.send(content, view=self)
    
    @ui.button(label="Enter code!", style=discord.ButtonStyle.primary)
    async def open_modal(self, interaction: discord.Interaction, button: ui.Button):
        # Check user
        if interaction.user != self.user:
            await interaction.response.send_message("No, not you!", ephemeral=True)
            return
        
        # Use send_modal to pop the window up!
        Logger.info("Try send modal")
        try:
            await interaction.response.send_modal(CodeEnterModal(self))
        except Exception as error:
            Logger.warning("Error sending modal")
            Logger.warning(type(error))
            Logger.warning(str(error))
            await interaction.response.send_message("Error sending modal")
    
    @override
    async def on_timeout(self):
        await super().on_timeout()
        await self.channel.send(f"Timeout! Permission not granted!")
        Logger.info(f"Timeout! Permission not granted!")
        self.stopped = True
    
    @override
    async def stop(self):
        self.stopped = True
        self.clear_items()
        btn = ui.Button(label="Pemission Granted!", style=discord.ButtonStyle.primary)
        self.add_item(btn)
        await super().stop()

class InteractDeferCodeEnterView(CodeEnterView):
    """
    You must pass in the interaction
    """
    interact: Interaction
    
    def __init__(self, interact: Interaction, code: int, user: User | Member, channel: TextChannel | None = None, timeout: float | None = 60):
        super().__init__(code, user, interact=interact, channel=channel, timeout=timeout)
    
    @override
    async def send(self, content: str | None = None):
        interaction = self.interact
        if not interaction.response.is_done():
            await interaction.response.send_message(content, view=self)
        else:
            await interaction.followup.send(content, view=self)

class GuildCodeEnterView(CodeEnterView):
    inviter: User | Member
    guild: Guild
    channel: TextChannel | None

    def __init__(self, code: int, inviter: User | Member, guild: Guild, channel: TextChannel | None = None, timeout: float | None = 60):
        super().__init__(code=code, user=inviter, channel=channel, timeout=timeout)

        self.inviter = inviter
        self.guild = guild
        if not self.channel:
            self.channel = self.guild.system_channel
