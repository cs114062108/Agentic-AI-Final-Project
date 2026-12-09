from __future__ import annotations

import discord
from discord.ext import commands
from discord import app_commands
from discord.ext.commands import has_permissions, MissingPermissions, is_owner
from discord import Member, User
from discord import Interaction

# API
from src.data.api import *
# Logger
from src.utils import Logger
# Loader
from src.utils import loader
# Helper
from src.utils import send_error, send_error_ctx
from src.utils import helper
from src.life_store import LifeError

# Bot Engine
from src.core.bot_engine import BotEngine

# Set the intents of the bot (Intents)
# Make sure to enable these permissions in the Discord Developer Portal.
intents = discord.Intents.default()
intents.message_content = True  # Read message context
intents.members = True          # Handle member-related events
intents.dm_messages = True      # Handle private direct messages
intents.guilds = True

# Instantiate the bot engine
bot = BotEngine(intents=intents, guilds=GUILDS, guild=GUILD)

# --- Prefix commands ---
@bot.command()
@is_owner()
async def clear(ctx: commands.Context, bot_name: str):
    """Clear app commands from guilds (Developer only, run only once)"""
    # Check Developer
    condition = await bot.is_owner(ctx.author)
    if not condition:
        await ctx.message.reply("You have to be my developer to tell bot to remove app command!")
        return
    
    # Check bot name
    if bot_name != bot.user.name.split()[0]:
        await ctx.message.reply(f"Ohh, I am not {bot_name}!")
        return
    
    # Remove
    await bot.clear_app_commands(ctx)

@bot.command()
@is_owner()
async def sync(ctx: commands.Context, bot_name: str):
    """Sync app commands (Developer only)"""
    # Check Developer
    condition = await bot.is_owner(ctx.author)
    if not condition:
        await ctx.message.reply("You have to be my developer to tell bot to sync app command!")
        return
    
    # Check bot name
    if bot_name != bot.user.name.split()[0]:
        await ctx.message.reply(f"Ohh, I am not {bot_name}!")
        return
    
    # Sync
    await bot.sync_app_commands(ctx)

@bot.command()
async def cmd(ctx: commands.Context):
    """Command list for you"""
    await ctx.send("This is the command list for you")
    await ctx.send_help()

@bot.command()
@is_owner()
async def unload(ctx: commands.Context, extension: str, bot_name: str):
    """Unload cog file (Developer only)"""
    # Check Developer
    condition = await bot.is_owner(ctx.author)
    if not condition:
        await ctx.message.reply("You have to be my developer to unload cog files!")
        return
    
    # Check bot name
    if bot_name != bot.user.name.split()[0]:
        await ctx.message.reply(f"Ohh, I am not {bot_name}!")
        return
    
    await bot.unload_extension(f"src.cogs.{extension}")
    Logger.info(f"Unloading extention: {extension}")
    await ctx.send(f"Unloaded {extension} done.")
    await ctx.send_help()

@unload.error
async def unload_error(ctx: commands.Context, error: commands.CommandError):
    if isinstance(error, commands.MissingPermissions):
        await send_error_ctx(ctx, "You must be an admin to unload cog files!")
    elif isinstance(error, commands.CommandInvokeError):
        await send_error_ctx(ctx, "Such cog file has not been loaded")
    elif isinstance(error, commands.MissingRequiredArgument):
        await send_error_ctx(ctx, "Unload what?")
    else:
        await send_error_ctx(ctx, "WTF unload error!!!")

@bot.command()
@is_owner()
async def load(ctx: commands.Context, extension: str, bot_name: str):
    """load cog file (Developer only)"""
    # Check Developer
    condition = await bot.is_owner(ctx.author)
    if not condition:
        await ctx.message.reply("You have to be my developer to load cog files!")
        return
    
    # Check bot name
    if bot_name != bot.user.name.split()[0]:
        await ctx.message.reply(f"Ohh, I am not {bot_name}!")
        return
    
    await bot.load_extension(f"src.cogs.{extension}")
    Logger.info(f"Loading extention: {extension}")
    await ctx.send(f"Loaded {extension} done.")
    await ctx.send_help()

@load.error
async def load_error(ctx: commands.Context, error: commands.CommandError):
    if isinstance(error, commands.MissingPermissions):
        await send_error_ctx(ctx, "You must be an admin to load cog files!")
    else:
        await check_load_error(ctx, error)

@bot.command()
async def reload(ctx: commands.Context, extension: str, bot_name: str):
    """Reload refresh cog file (Developer only)"""
    # Check Developer
    condition = await bot.is_owner(ctx.author)
    if not condition:
        await ctx.message.reply("You have to be my developer to reload cog files!")
        return
    
    # Check bot name
    if bot_name != bot.user.name.split()[0]:
        await ctx.message.reply(f"Ohh, I am not {bot_name}!")
        return
    
    await bot.reload_extension(f"src.cogs.{extension}")
    Logger.info(f"Reloading extention: {extension}")
    await ctx.send(f"Reloaded {extension} done.")
    await ctx.send_help(extension.capitalize())

@reload.error
async def reload_error(ctx: commands.Context, error: commands.CommandError):
    if isinstance(error, commands.MissingPermissions):
        await send_error_ctx(ctx, "You must be an admin to unload cog files!")
    else:
        await check_load_error(ctx, error)

@bot.command()
async def developer(ctx: commands.Context):
    """Says if user is the bot's developer"""
    condition = await bot.is_owner(ctx.author)
    if condition:
        await ctx.message.reply(f"{ctx.author.mention} Access granted, Developer!")
    else:
        await ctx.message.reply(f"{ctx.author.mention} You are NOT my developer!")

async def check_load_error(ctx: commands.Context, error: commands.CommandError):
    if isinstance(error, commands.CommandInvokeError):
        if "ExtensionNotFound" in str(error):
            await send_error_ctx(ctx, "No such cog file")
        elif "ExtensionFailed" in str(error):
            author = ctx.author
            await send_error_ctx(ctx, f"There may be a syntax or runtime error. Go check the cog file's code, {author.mention}")
        elif "ExtensionNotLoaded" in str(error): # reload
            await send_error_ctx(ctx, "Such cog file has not been loaded")
        elif "ExtensionAlreadyLoaded" in str(error):
            await send_error_ctx(ctx, "Such cog file is already loaded")
        else:
            await send_error_ctx(ctx, "WTF cog loading reloading INVOKE error!")
    elif isinstance(error, commands.MissingRequiredArgument):
        await send_error_ctx("Load what?")
    else:
        await send_error_ctx("WTF load error!!!")

# --- Slash Commands ---
"""
NOTE Discord: When started running slash commands, the bot must send a message by default in the chat by 3 seconds
"""
@bot.tree.command(name="say_main_hello", description="Say main hello to the world! {main}")
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def say_main(interaction: discord.Interaction):
    await interaction.response.send_message("Hello world by main slash command!")

@bot.tree.command(name="developer_eval", description="Developer only command {main}")
async def developer_eval_slash(interaction: discord.Interaction):
    condition = await bot.is_owner(interaction.user)
    if condition:
        await interaction.response.send_message(f"{interaction.user.mention} Access granted, Developer!", ephemeral=True)
    else:
        await interaction.response.send_message(f"{interaction.user.mention} You are not my developer!")

@bot.tree.command(name="set_default_color", description="Set the bot's default color, Developer only command {main}")
@app_commands.guild_only()
@helper.bot_in_guild()
async def set_default_color(interaction: discord.Interaction):
    condition = await bot.is_owner(interaction.user)
    if not condition:
        await interaction.response.send_message(f"{interaction.user.mention} You are not my developer!")
        return
    # Acknowledge that a message should be sent later (ignore the default 3 seconds)
    await interaction.response.defer(ephemeral=True)
    await bot.set_default_role_color(interaction.guild, interaction)

# Slash command error
@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if interaction.extras.get('family_error_handled'):
        return
    original = getattr(error, 'original', error)
    if isinstance(original, LifeError):
        await send_error(interaction, str(original))
        return
    if isinstance(error, app_commands.MissingPermissions):
        msg_str = f"You need the following permissions: {error.missing_permissions}"
        await send_error(interaction, msg_str)
        Logger.info(msg_str)
        return
    elif isinstance(error, app_commands.CommandOnCooldown):
        msg_str = f"Slow down! Try again in {error.retry_after:.2f}s."
        await send_error(interaction, msg_str)
        Logger.info(msg_str)
        return
    elif isinstance(error, helper.BotNotInGuildError):
        await send_error(interaction, error)
        Logger.warning(type(error))
        Logger.warning(error)
        Logger.info("BotNotInGuildError Handled!")
        return
    elif isinstance(error, app_commands.CommandInvokeError):
        msg_str = "CommandInvokeError, please report to the owner"
        await send_error(interaction, msg_str)
        Logger.info(msg_str)
        Logger.info(error)
        
        report_msg = msg_str + ":\n"
        report_msg += str(error)
        await bot.report_to_owner(report_msg)
    else:
        # Log the error so you can see what went wrong in the console
        msg_str = "Unhandled Slash Command Error:"
        Logger.warning(msg_str)
        Logger.warning(error.__class__.__name__)
        Logger.warning(str(error))
        await send_error(interaction, "An unexpected error occurred, please report to the owner!!")
        
        report_msg = msg_str + "\n"
        report_msg += error.__class__.__name__ + "\n"
        report_msg += str(error)
        await bot.report_to_owner(report_msg)
        return
    Logger.info("Slash command error handled")

BotService = bot
