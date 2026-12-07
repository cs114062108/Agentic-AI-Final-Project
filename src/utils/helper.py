"""The module of helper functions and decorators"""

import discord
from discord.ext import commands
from discord import app_commands

import asyncio
import functools

from src.data.api import *
from src.utils import Logger

from typing import Callable, TypeVar

T = TypeVar('T')

# Command Type
from typing import Union, Optional
from discord.app_commands import Command, AppCommand, ContextMenu, Group
CommandType = Union[Command, Group, ContextMenu, AppCommand]

# --- Helper functions ---
async def send_error(interaction: discord.Interaction, msg_str: str):
    """Send slash command error message"""
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg_str, ephemeral=True)
        else:
            await interaction.response.send_message(msg_str, ephemeral=True)
    except Exception:
        Logger.warning("Failed to send error message to Discord")
        
async def send_error_ctx(ctx: commands.Context, msg_str: str):
    """Send prefix command error message"""
    try:
        await ctx.send(msg_str)
    except Exception:
        Logger.warning("Failed to send error message to Discord")

async def run_blocking(func, *args):
    """Auxiliary tool: Add synchronized functions to a thread pool for execution."""
    loop = asyncio.get_running_loop()
    # Use partial fixed parameters to assign the task to a pre-defined Executor for execution.
    return await loop.run_in_executor(None, functools.partial(func, *args))

# --- Helper decorators ---
# Define a decorator helper function
def maybe_guilds(func):
    """
    When in the cloud, do not add any guild restrictions (make it a global command)
    When local, it is limited to the development server
    """
    return func 
if IS_CLOUD:
    # When in the cloud, do not add any guilds restrictions (make it revert to global commands).
    Logger.info("On cloud, set app command guilds decorator to do nothing")
else:
    # When local, this is limited to the development server.
    #Logger.info("Not on cloud, has app command guilds decorator")
    Logger.info("Now I want to test global commands even not on cloud")
    #maybe_guilds = app_commands.guilds(*GUILDS)

def disable_command(func):
    """Disable the app command"""
    return func
disable_command = app_commands.guilds(*[])

def family_member_only(cmd: CommandType):
    """Decorator that adds a 'family_member_only' attribute to a command, but it isn't mandatory
    
    Must place on top of all the decorators
    """
    if not hasattr(cmd, "family_member_only"):
        #print(hasattr(cmd, "family_member_only"))
        cmd.family_member_only = True
        #print(hasattr(cmd, "family_member_only"))
    
    return cmd

def is_family_member_only(cmd: CommandType) -> bool:
    """Function that checkes if a command is family member only"""
    #print(cmd.__dict__)
    if not hasattr(cmd, "family_member_only"):
        return False
    
    return cmd.family_member_only

def handle_429(func):
    """
    Custom decorator: Specifically designed to catch and handle 429 errors.
    It can be applied to any async function.
    """
    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        try:
            return await func(*args, **kwargs)
        except discord.HTTPException as e:
            if e.status == 429:
                # Attempt to obtain the wait time from the response header; if not, default to 5 seconds.
                retry_after = e.response.headers.get("Retry-After", 5)
                Logger.warning(f"🛑 429 Rate Limit detected! Function {func.__name__} triggered the limit.")
                Logger.warning(f"Suggested waiting time: {retry_after} seconds.")
                
                # Here you can decide based on your needs: whether to report an error directly or automatically wait and then retry.
                # The following example demonstrates "automatically wait and retry once".
                await asyncio.sleep(float(retry_after))
                Logger.info(f"🔄 Waiting for completion, retrying {func.__name__}...")
                return await func(*args, **kwargs)
            else:
                # The following example demonstrates "automatically wait and retry once".
                raise e
    return wrapper

class BotNotInGuildError(app_commands.AppCommandError):
    """
    Custom exception raised when a command is executed via User-Installable Context
    in a guild where the bot is not physically present.
    """
    def __init__(self, message: str = "The bot is not physically present in this server. Please invite the bot."):
        super().__init__(message)


def bot_in_guild() -> Callable[[T], T]:
    """
    A decorator for app commands (Slash Commands) to check if the bot itself 
    is physically joined as a member of the guild where the command is being run.
    
    This decorator supports DM (Direct Message) contexts. If the command is run in 
    a DM, interaction.guild is None, and the check will automatically pass (returns True).
    """
    async def predicate(interaction: discord.Interaction) -> bool:
        # 1. Dynamically check if the current command is configured as guild-only
        is_guild_only_command = False
        if interaction.command and hasattr(interaction.command, 'guild_only'):
            is_guild_only_command = interaction.command.guild_only
        
        # 2. If executed in DMs (interaction.guild is None)
        if not interaction.guild:
            # If the developer set this command to be guild_only, but it somehow ended up in DM,
            # or if we want to explicitly block it, we can handle it here.
            # Otherwise, for non-guild-only commands in DMs, we just let it pass.
            if is_guild_only_command:
                raise BotNotInGuildError("This guild-only command cannot be executed in DMs.")
            return True

        # 3. Check if the bot client actually has this guild in its local cache.
        # If the bot is not in the guild, get_guild will return None.
        bot_member = interaction.client.get_guild(interaction.guild.id)
        
        if bot_member is None:
            raise BotNotInGuildError(
                "The bot must be added to this server as an active member (not just as a User App) "
                "to execute this command. Please use the server invite link to invite the bot."
            )
            
        return True

    return app_commands.check(predicate)

# --- All ---
__all__ = [
    "send_error",
    "send_error_ctx",
    "run_blocking",
    "maybe_guilds",
    "disable_command",
    "handle_429"
]
