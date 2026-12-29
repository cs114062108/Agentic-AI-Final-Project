from __future__ import annotations

import discord
from discord.ext import commands, tasks
from discord import app_commands
from typing import Optional, Literal

import json

# Export file
import io

# Time counting
import time

# AI Agent
from src.agent.agent_service import AgentService

# Save history to spreads
from src.core.services import history_manager, family_manager, resource_manager

# API
from src.data.api import *
# Logger
from src.utils import Logger
# Helper
from src.utils import helper

def life_command_mention(name: str = "life") -> str:
    return resource_manager.get_app_command_mention_by_name(name)

class AICog(commands.Cog):
    bot: commands.Bot

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._life_chat_locks = {}
        
        # -- Start Background Tasks --
        self.save_chat_histories_task.start()
    
    # --- Background tasks ---
    def cog_unload(self):
        # Stop the tasks if the Cog is unloaded to prevent memory leaks
        self.save_chat_histories_task.cancel()
    
    @tasks.loop(minutes=1.0)
    async def save_chat_histories_task(self):
        # Check if histories are updated
        if not history_manager.updated:
            return

        Logger.info("Chat Histories updated, auto saving to spread:")
        
        saved = False
        succeed = False
        try:
            saved = await history_manager.save_histories_to_spread()
            succeed = True
        except Exception as error:
            Logger.warning(f"Error saving chat histories to spread: {error}")
            Logger.warning(f"{error.__class__.__name__}: {error}")
        
        if succeed:
            if saved:
                Logger.info("Histories succeeded saved to spread!")
            else:
                Logger.info("Already up to date, nothing to be saved!")
        else:
            Logger.info("Failed to save histories to spread!")
    
    @save_chat_histories_task.before_loop
    async def before_save_chat_histories_task(self):
        # Very important: Wait until the bot is logged in before starting
        Logger.info("Chat histories saving task waiting for ready!")
        await self.bot.wait_until_ready()
        Logger.info("Ready for chat histories saving task!")
    
    # --- Events ---
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Use gemini API directly in chat in some condition"""
        # Not the bot itself
        if message.author == self.bot.user:
            return
        
        # Not another bot
        if message.author.bot:
            return

        # Check if bot mentioned
        bot_mentioned = self.bot.user.mentioned_in(message)
        not_prefix = not message.content.startswith('!')

        # Non-household guild: allow anyone in any channel to chat by @mentioning, without life/grocery tools
        if message.guild and not family_manager.in_household(message.guild.id):
            if bot_mentioned and not_prefix:
                await self.call_chat(message, allow_household=False)
            return
        
        # Call chat with AI
        in_dm = not message.guild
        in_agent_channel = family_manager.message_in_agent_channel(message)
        is_member = family_manager.check_member(message.author) or await self.bot.is_owner(message.author)
        condition = (in_dm or in_agent_channel) and not_prefix
        if condition:
            if in_dm:
                if is_member: 
                    await self.call_chat(message, allow_household=True)
            elif in_agent_channel and bot_mentioned:
                if is_member:
                    await self.call_chat(message, allow_household=True)
                else:
                    await message.reply(f"你尚未登記為家庭成員，請管理者從 {life_command_mention()} → 家庭設定新增你。")
            return
        
        # Original bot mention reply
        if bot_mentioned:
            await message.reply(f'請到設定的聊天頻道 @我，或輸入 {life_command_mention()} 開啟生活面板。')
    
    # -- Helpers --
    async def call_chat(self, message: discord.Message, allow_household: bool = True):
        # Message should not be empty
        if not message.content:
            return
        
        user = message.author
        prompt = message.content
        
        # Strip bot mentions
        bot_mention = self.bot.user.mention
        is_reply = bot_mention not in prompt # Is actually replying to the bot's message
        mention_len = len(bot_mention)
        if prompt.startswith(bot_mention + ' '):
            prompt = prompt[mention_len+1:]
        elif prompt.startswith(bot_mention):
            prompt = prompt[mention_len:]
        if allow_household and not (family_manager.check_member(user) or await self.bot.is_owner(user)):
            return
        if prompt == "":
            return
        
        async with message.channel.typing():
            import asyncio
            lock = self._life_chat_locks.setdefault(user.id, asyncio.Lock())
            async with lock:
                if allow_household and not family_manager.check_member(user):
                    return
                member = (family_manager.get_member_data_by_id(user.id) or {}) if allow_household else {}
                alias = member.get('alias') or member.get('role') or user.display_name
                response_text = await AgentService.chat_engage(
                    user_id=str(user.id),
                    prompt=prompt,
                    user_name=alias,
                    allow_household=allow_household,
                )
                draft_ids = AgentService.take_pending_drafts(str(user.id)) if allow_household else []
            if allow_household and not family_manager.check_member(user):
                return
            response_text += f"\n\n-# Powered by `{AgentService.model_name}`"
            clamped_response_text = response_text[:1900]
            
            # Reply the AI's response anyway
            await message.reply(clamped_response_text, allowed_mentions=discord.AllowedMentions.none())
            
            # Model answers can include earlier financial context, so always open them privately.
            if allow_household and ((message.guild is not None and is_reply) or draft_ids):
                from src.life_ui import AIResultView
                if message.guild is None:
                    await message.reply(f'已整理好內容。請到家庭伺服器使用 {life_command_mention()} 查看待確認草稿，並在那裡確認操作。', allowed_mentions=discord.AllowedMentions.none())
                    return
                view = AIResultView(self.bot, user.id, clamped_response_text, draft_ids)
                view.message = await message.reply('已整理好你的草稿，點下方按鈕查看與確認。' if draft_ids else '已整理好回覆，點下方按鈕私下查看。',
                                                   view=view, allowed_mentions=discord.AllowedMentions.none())
    
    # -- Get chat history --
    #@helper.family_member_only
    @app_commands.command(name="get_chat_history", description="Get chat history with Gemini AI as a file or text")
    @app_commands.describe(user="Target user to view history for", 
                           export_format="Choose export format: Readable Markdown text or JSON data",
                           show_others="Wheter you want to show others or not")
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @helper.maybe_guilds
    async def get_chat_history(self, interaction: discord.Interaction, 
                               user: Optional[discord.User] = None,
                               export_format: Literal["JSON", "Markdown (Readable)"] = "JSON",
                               show_others: Literal["True", "False"] = "False"):
        # Acknowledge that a message should be sent later (ignore the default 3 seconds)
        in_guild = interaction.guild is not None
        is_agent_channel = in_guild and family_manager.interact_in_agent_channel(interaction)
        ephemeral = in_guild and not(show_others == "True")
        await interaction.response.defer(ephemeral=ephemeral)
        
        # Check bot
        requester = interaction.user
        target_user = user or requester
        if target_user.bot:
            await interaction.followup.send(f"{user.mention} is a bot. It won't have any chat history with the AI!")
            return
        
        # Check member or owner
        is_owner = await self.bot.is_owner(requester)
        is_member = family_manager.check_member(requester) or is_owner
        is_checking_others = (user is not None) and (user != requester)
        if is_checking_others:
            if not is_owner:
                await interaction.followup.send(f"{requester.mention}, you can only export your own chat history.")
                return
        
        if not is_member:
            await interaction.followup.send('僅有效家庭成員可查看自己的聊天紀錄。', ephemeral=True)
            return

        # Deal with format
        if export_format == "JSON":
            #chat_history = GeminiAI.export_chat_history(target_user)
            chat_history = history_manager.get_chat_histories(target_user)
            if chat_history: chat_history = chat_history[1:]
            chat_history_text = json.dumps(chat_history, indent=2, ensure_ascii=False)
            file_name = f"chat_history_{target_user.display_name}.json"
        else:
            #chat_history_text = GeminiAI.format_chat_history_readable(target_user)
            chat_history_text = history_manager.get_chat_history_readable(target_user)
            file_name = f"chat_history_{target_user.display_name}.md"
        
        # Check size to send directly as message or export as Discord file attachment
        if len(chat_history_text) <= 1800:
            output_text = f"This is the chat history for {target_user.mention}:\n"
            if export_format == "JSON":
                output_text += f"```json\n{chat_history_text}\n```"
            else:
                output_text += chat_history_text
            await interaction.followup.send(output_text)
        else:
            # Buffer for file attachment
            output_text = f"This is the chat history for {target_user.mention} (Exceeded character limit, export as attached file):"
            try:
                file_buffer = io.BytesIO(chat_history_text.encode('utf-8'))
                discord_file = discord.File(fp=file_buffer, filename=file_name)
                await interaction.followup.send(output_text, file=discord_file)
            except Exception:
                max_lenth = 20
                output_text += f"\n(File too large, only export the last {max_lenth} histories)"
                if chat_history:
                    chat_history = chat_history[-max_lenth:]
                file_buffer = io.BytesIO(chat_history_text.encode('utf-8'))
                discord_file = discord.File(fp=file_buffer, filename=file_name)
                await interaction.followup.send(output_text, file=discord_file)
    
    # -- Save chat histories to spread --
    @helper.family_member_only
    @app_commands.command(name="save_chat_histories", description="Save all the chat histories to spread")
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @helper.maybe_guilds
    async def save_chat_histories(self, interaction: discord.Interaction):
        in_guild = interaction.guild is not None
        is_agent_channel = in_guild and family_manager.interact_in_agent_channel(interaction)
        ephemeral = in_guild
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
            saved = await history_manager.save_histories_to_spread()
            succeed = True
        except Exception as error:
            Logger.warning(f"Error saving histories to spread: {error}")
            Logger.warning(f"{error.__class__.__name__}: {error}")
        
        if succeed:
            if saved:
                await interaction.followup.send("Histories succeeded saved to spread!")
            else:
                await interaction.followup.send("Already up to date, nothing to be saved!")
        else:
            await interaction.followup.send("Failed to save histories to spread!")
        

async def setup(bot: commands.Bot):
    await bot.add_cog(AICog(bot))

