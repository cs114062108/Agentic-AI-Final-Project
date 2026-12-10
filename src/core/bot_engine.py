from __future__ import annotations

import discord
from discord.ext import commands

import os
import sys
import traceback
from typing import override
from src.family_access import HouseholdCommandTree
from src.command_sync import CommandSynchronizer
import asyncio

"""
For resource_manager to get bot's emojis, stickers, sounds
"""
from src.core.services import resource_manager, family_manager, history_manager
from src.agent.agent_service import AgentService

# API
from src.data.api import *
# Logger
from src.utils import Logger
# Helper
from src.utils.helper import send_error_ctx

class BotEngine(commands.Bot):
    # My guilds
    guild: discord.Object | None
    my_guilds: list[discord.Object]
    # Owner
    owner: discord.User | None
    # For cogs
    initial_extensions: list[str]
    # Sync app commands
    syncing: bool = False
    synced: bool = False
    
    def __init__(self, intents: discord.Intents, guilds: list[discord.Object] | None = None, guild: discord.Object | None = None):
        super().__init__(command_prefix='!', intents=intents, tree_cls=HouseholdCommandTree)
        self.command_sync = CommandSynchronizer(self.tree)
        self._sync_retry_task = None
        
        # My guilds
        self.guild = guild
        if guilds is not None:
            self.my_guilds = guilds
        else:
            self.my_guilds = []

        # Owner
        self.owner = None
        
        # cogs
        self.initial_extensions = []
        for filename in os.listdir("./src/cogs"):
            if filename.endswith(".py"):
                self.initial_extensions.append("src.cogs." + filename[:-3]) # import cogs like module
        Logger.info(f"initial_extensions = {self.initial_extensions}")

    @staticmethod
    async def setup_services():
        """Setup other services"""
        Logger.info("Setup other services")
        print("-------------------------------------------------------------------------------------------------------------")
        
        # Asynchronous setups
        to_setup = [ 
            family_manager.setup(),
            history_manager.setup()
        ]
        
        await asyncio.gather(*to_setup)
        
        print("-------------------------------------------------------------------------------------------------------------")
    
    async def passes_bot(self):
        """Passes the bot instance to some other services"""
        Logger.info("Passing the bot instance to other services")
        # For resource_manager to get bot's emojis, stickers, sounds
        resource_manager.pass_bot(self)
        history_manager.pass_bot(self)
        await family_manager.pass_bot(self)
    
    async def setup_hook(self):
        """Run when setting up"""
        # -- Setup other services --
        await self.setup_services()
        
        # -- Pass bot --
        await self.passes_bot()
        
        # Load cogs
        Logger.info(f"Loading {len(self.initial_extensions)} cog files")
        count = 0
        failures = []
        for extension in self.initial_extensions:
            try:
                Logger.info(f"Loading extention: {extension}")
                await self.load_extension(extension)
                count += 1
            except Exception as e:
                failures.append(extension)
                Logger.warning(f"Error loading '{extension}' cog: {e}")
        Logger.info(f"Loaded {count}/{len(self.initial_extensions)} cog files")
        if failures:
            raise RuntimeError('功能模組載入失敗，取消指令同步：' + ', '.join(failures))
        self.command_sync.ready = True
        await self.sync_app_commands()
    
    async def on_ready(self):
        """After the bot has connected to Discord"""
        # Preparing Presence
        ready = discord.Activity(type=discord.ActivityType.listening, name="On preparing...")
        await self.change_presence(status=discord.Status.do_not_disturb, activity=ready)
        
        # Load slash commands
        if not self.command_sync.synced:
            if self._sync_retry_task is None or self._sync_retry_task.done():
                self._sync_retry_task = asyncio.create_task(self._retry_command_sync())
        
        # Ready Presence
        Logger.info(f"Current log in user: {self.user.name} (ID: {self.user.id})")
        life_command_mention = resource_manager.get_app_command_mention_by_name("life")
        game = discord.Game(f"LifeTogether｜{life_command_mention} 開啟生活面板")
        music = discord.Activity(type=discord.ActivityType.listening, name="Huntrix Golden Takedown")
        game_stream = discord.Streaming(name="Google Gemini Nano Banana", url="https://gemini.google.com/app")
        await self.change_presence(status=discord.Status.online, activity=game)
    
    # Clear app commands from guilds, only do this once
    async def clear_app_commands(self, ctx: commands.Context | None = None):
        """Clear app commands from guilds, only do this once"""
        if IS_CLOUD:
            if ctx: await ctx.send("Is on cloud, do nothing")
            Logger.info("Is on cloud, do nothing")
            return
        
        if not self.my_guilds:
            return
        
        if ctx: await ctx.send(f"Clearing all app commands from {len(self.my_guilds)} guilds")
        Logger.info(f"Clearing all app commands from {len(self.my_guilds)} guilds")
        for guild in self.my_guilds:
            try:
                self.tree.clear_commands(guild=guild)
                await self.tree.sync(guild=guild)
            except Exception as err:
                Logger.warning("Error clearing command")
                Logger.warning(type(err))
                Logger.warning(str(err))
        if ctx: await ctx.send(f"Cleared all app commands from {len(self.my_guilds)} guilds")
        Logger.info(f"Cleared all app commands from {len(self.my_guilds)} guilds")
    
    async def sync_app_commands(self, ctx: commands.Context | None = None, *, force=False):
        try:
            commands_synced = await self.command_sync.sync(force=force)
            self.synced = self.command_sync.synced
            if commands_synced is not None:
                resource_manager._synced_commands = commands_synced
                help_cog = self.get_cog('Help')
                if help_cog:
                    help_cog.all_commands = []
                    help_cog.categories = {}
                Logger.info(f'Synced all {len(commands_synced)} global slash commands')
            if ctx:
                await ctx.send('指令同步成功。' if self.synced else '功能模組尚未完整載入。')
            return self.synced
        except Exception as error:
            self.synced = False
            Logger.warning(f'指令同步失敗，將自動重試：{type(error).__name__}: {error}')
            if ctx:
                await ctx.send('指令同步失敗，系統會重試。也可使用 /family status retry_sync:True。')
            return False

    async def _retry_command_sync(self):
        delay = 30
        while not self.is_closed() and not self.command_sync.synced:
            await asyncio.sleep(delay)
            await self.sync_app_commands(force=True)
            delay = min(delay * 2, 300)

    async def close(self):
        if self._sync_retry_task and not self._sync_retry_task.done():
            self._sync_retry_task.cancel()
            await asyncio.gather(self._sync_retry_task, return_exceptions=True)
        await super().close()

    async def send_to_owner(self, msg_text: str) -> discord.Message | None:
        message = None
        if self.owner:
            message = await self.owner.send(msg_text)
            Logger.info("Succeeded sent message to owner")
        else:
            Logger.warning("Failed, owner not found")
        return message

    async def report_to_owner(self, issue_text: str):
        """Report an issue in format to the owner"""
        output_text = f"```\n{issue_text}\n```"
        await self.send_to_owner(output_text)

    @override
    async def is_owner(self, user: discord.User):
        is_bot_owner = await super().is_owner(user)

        if not self.owner:
            if is_bot_owner:
                self.owner = user
            if self.owner:
                Logger.info("Found owner!")
                Logger.info("Send to owner!")
                #msg_text = f"Greetings, my owner {self.owner.display_name}!"
                #await self.send_to_owner(msg_text)
                #await self.report_to_owner(msg_text)

        return is_bot_owner
      
    @override
    async def on_message(self, message: discord.Message):
        """Triggers when a new message arrives."""
        in_guild = True
        if message.guild and not family_manager.in_household(message.guild.id):
            return
        
        # Exclude the bot's own messages to avoid infinite loops.
        if message.author == self.user:
            return

        # Exclude cases where the other party is also a bot
        if message.author.bot:
            return
        
        # Check if is owner
        if not self.owner:
            await self.is_owner(message.author)
        
        # 1. Determine if it is a direct message (DM)
        if message.guild is None:
            Logger.info(f"Receives direct message from {message.author}: {message.content}")
            #await message.author.send(f"Greetings {message.author.mention}! This is a reply in a personal chatroom!", delete_after=0.1)
            in_guild = False # Terminate after processing the private message; do not execute subsequent logic.

        # 2. Determine if it is a server-wide message
        else:
            Logger.info(f"In guild [{message.guild.name}] channel [{message.channel.name}] received message from {message.author.display_name} {message.author}")
            Logger.info(message.content)
            # Server-wide features, such as keyword detection, can be implemented here.
            if not message.author.bot:
                if "help" in message.content.lower() and not("!help" in message.content.lower()):
                    await message.reply("Do you need help? Try using !help or !cmd to see the list of commands.")
                
                if message.content.lower().startswith("hello"):
                    #await message.channel.send(f"Hi there, {message.author.display_name}!")
                    await message.reply(f"**Hi** *there*, {message.author.mention}!")
                    await message.channel.send(f"I am ||**{self.user.display_name}**||! Nice to meet you!")
            
        # Ensure commands (e.g., !hello) are still executed correctly.
        if in_guild:
            await self.process_commands(message)
    
    @override
    async def on_error(self, event_method: str, *args, **kwargs):
        """Catch unhandled exceptions in all general events (on_message, on_ready, etc.)"""
        exc_type, exc_value, exc_tb = sys.exc_info()
        tb_str = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        
        error_msg = f"⚠️ [Event Error] An uncaught error occurred in the event `{event_method}`:\n{tb_str}"
        Logger.warning(error_msg)
        
        # Prevent infinite loops caused by errors within `report_to_owner` itself; 
        # truncate excessively long tracebacks and notify the developer via private message.
        try:
            await self.report_to_owner(error_msg[:1900])
        except Exception:
            pass
    
    # Pefix command error
    @override
    async def on_command_error(self, ctx: commands.Context, error: commands.errors.CommandError):
        """discord.py error handling"""
        if isinstance(error, commands.MissingPermissions):
            await send_error_ctx(ctx, "You don't have permission to run this command")
            Logger.info("CommandError handled: Missing permissions")
        elif isinstance(error, commands.NotOwner):
            await send_error_ctx(ctx, "You don't have permission to run this command, you are not my developer")
            Logger.info("CommandError handled: Not owner")
        elif isinstance(error, commands.errors.CommandNotFound):
            await send_error_ctx(ctx, str(error))
            Logger.info("CommandError handled: Command not found")
        elif isinstance(error, commands.MissingRequiredArgument):
            await send_error_ctx(ctx, "Some arguments missing")
            await send_error_ctx(ctx, str(error))
            Logger.info("CommandError handled: Missing required arguments")
        else:
            Logger.warning(type(error))
            Logger.warning(str(error))

    # Set default role color
    async def set_default_role_color(self, guild: discord.Guild, interaction: discord.Interaction | None = None):
        # Get the bot's own member object in this specific server
        me = guild.me
        
        # Find the "Integrated Role" 
        # This is the role that shares the bot's name and is managed by the bot
        for role in guild.roles:
            if role.managed and role.name == me.name:
                try:
                    # Set the color (e.g., Blurple or a custom Hex)
                    await role.edit(colour=discord.Color.from_str("#BF75DF"), reason="Auto-color on join")
                    Logger.info(f"Successfully colored my role in {guild.name}")
                    if interaction:
                        await interaction.followup.send(f"Successfully colored my role in {guild.name}")
                except discord.Forbidden:
                    Logger.info(f"I don't have permission to edit my role in {guild.name}")
                    if interaction:
                        await interaction.followup.send(f"I don't have permission to edit my role in {guild.name}")
                break
        else:
            Logger.info(f"I did not found my role in {guild.name}")
            if interaction:
                await interaction.followup.send(f"I did not found my role in {guild.name}")

    # Start the bot with retry
    async def start_with_retry(self, token: str):
        """
        Startup function with a retry mechanism to handle "429 Too Many Requests" errors.
        """
        retry_count = 0
        max_retries = 5
        backoff = [10, 30, 60, 120, 300] # seconds

        while retry_count < max_retries:
            try:
                await self.start(token)
                break
            except discord.errors.HTTPException as e:
                if e.status == 429:
                    wait_time = backoff[min(retry_count, len(backoff)-1)]
                    Logger.warning(f"⚠️ Hit Discord rate limit (429). Try changing the region or wait {wait_time} seconds before retrying...")
                    try:
                        retry_after = e.response.headers.get("Retry-After")
                        retry_after = int(retry_after)
                        Logger.warning(f"Discord recommended wait time (seconds): {retry_after}")
                        await asyncio.sleep(retry_after)
                    except Exception as e:
                        Logger.warning("Some error happend, failed to wait for recommended seconds")
                    await asyncio.sleep(wait_time)
                    retry_count += 1
                else:
                    raise


if __name__ == "__main__":
    async def main_test():
        await BotEngine.setup_services()
    
    asyncio.run(main_test())
