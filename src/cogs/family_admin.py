"""Discord entry points for durable household administration."""
from __future__ import annotations

import asyncio
import json

import discord
from discord import app_commands
from discord.ext import commands

from src.core.services import family_manager, resource_manager
from src.family_access import check_channel, require_manager
from src.life_store import LifeError
from src.utils import Logger


async def send_private(interaction: discord.Interaction, content=None, *, embed=None, view=None):
    options = {'ephemeral': True, 'allowed_mentions': discord.AllowedMentions.none()}
    if embed is not None:
        options['embed'] = embed
    if view is not None:
        options['view'] = view
    if interaction.response.is_done():
        return await interaction.followup.send(content, wait=True, **options)
    await interaction.response.send_message(content, **options)
    return await interaction.original_response()


class ConfirmChange(discord.ui.View):
    """Recheck actor, live permissions and persisted revision on every confirmation."""
    bot: commands.Bot
    requester_id: str
    message: discord.Message | None
    
    def __init__(self, bot: commands.Bot, manager, requester_id: str, apply):
        super().__init__(timeout=120)
        self.bot = bot
        self.manager = manager
        self.requester_id = requester_id
        self.apply = apply
        self.message = None
        self._lock = asyncio.Lock()
        self._completed = False

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user.id != self.requester_id:
            await send_private(interaction, '只有發起這次操作的人可以確認或取消。')
            return False
        try:
            await require_manager(self.bot, self.manager, interaction)
        except LifeError as error:
            await send_private(interaction, str(error))
            return False
        return True

    @discord.ui.button(label='確認變更', style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Also guard here so direct invocation cannot skip authorization.
        if not await self.interaction_check(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        async with self._lock:
            if self._completed or self.is_finished():
                await send_private(interaction, '這次確認已完成或逾時，請重新執行指令。')
                return
            try:
                await require_manager(self.bot, self.manager, interaction)
                result = await self.apply(interaction)
            except LifeError as error:
                await send_private(interaction, str(error))
                return
            except Exception as error:
                Logger.warning(f'Family change failed: {type(error).__name__}')
                await send_private(interaction, '儲存失敗，請稍後重試，或使用 /family status 查看狀態。')
                return
            self._completed = True
            self.stop()
            if self.message is not None:
                try:
                    await self.message.edit(content=result, view=None)
                except discord.HTTPException:
                    Logger.info('Family change committed; confirmation display could not be updated')
            await send_private(interaction, result)

    @discord.ui.button(label='取消', style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self.interaction_check(interaction):
            return
        async with self._lock:
            self._completed = True
            self.stop()
            await interaction.response.edit_message(content='已取消操作。', view=None)

    async def on_timeout(self):
        if self.message is not None:
            try:
                await self.message.edit(content='確認已逾時，請重新執行指令。', view=None)
            except discord.HTTPException:
                pass


class FamilyAdminCog(commands.GroupCog, group_name='family', group_description='共同生活設定與管理'):
    bot: commands.Bot
    
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.manager = family_manager
        self.store = family_manager.life_store

    async def begin(self, interaction: discord.Interaction):
        await require_manager(self.bot, self.manager, interaction)
        await interaction.response.defer(ephemeral=True)

    async def channel(self, interaction: discord.Interaction, channel):
        return await check_channel(self.bot, self.manager, interaction.guild, channel)

    async def commit(self, operation, *args):
        return await self.manager.commit_family_change(operation, *args)

    async def ask(self, interaction: discord.Interaction, message: discord.Message, apply):
        view = ConfirmChange(self.bot, self.manager, interaction.user.id, apply)
        view.message = await send_private(interaction, message, view=view)

    async def cog_app_command_error(self, interaction: discord.Interaction, error):
        interaction.extras['family_error_handled'] = True
        original = getattr(error, 'original', error)
        if isinstance(original, (LifeError, ValueError)):
            await send_private(interaction, str(original))
        else:
            Logger.warning(f'Family command failed: {type(original).__name__}: {original}')
            await send_private(interaction, '操作失敗，請使用 /family status 檢查，或稍後重試。')

    @app_commands.command(name='setup', description='初次指定聊天頻道並登記自己，檢查 Bot 頻道權限')
    @app_commands.describe(channel='家庭聊天文字頻道，省略時使用目前頻道', name='初次登記時助理使用的稱呼')
    async def setup_family(self, interaction: discord.Interaction, channel: discord.TextChannel | None = None, name: str | None = None):
        await self.begin(interaction)
        channel = await self.channel(interaction, channel or interaction.channel)
        snapshot = self.store.family_snapshot()
        existing = snapshot['members'].get(str(interaction.user.id), {})
        record = {
            'id': str(interaction.user.id), 'name': interaction.user.name,
            'display_name': interaction.user.display_name,
            'alias': name or existing.get('alias') or interaction.user.display_name,
        }
        async def apply(current):
            await require_manager(self.bot, self.manager, current)
            await self.channel(current, channel)
            await self.commit(self.store.setup_family, current.guild_id, current.user.id,
                              record, channel.id, snapshot['revision'])
            family_add = resource_manager.get_app_command_mention_by_name("family add")
            life_dashboard = resource_manager.get_app_command_mention_by_name("life_dashboard")
            return f'設定完成，現在可以使用 {family_add} 新增成員，並用 {life_dashboard} 查看總覽。'
        if snapshot['chat_channel_id'] and snapshot['chat_channel_id'] != str(channel.id):
            await self.ask(interaction, f'確認把聊天頻道改為 #{channel.name}，並登記操作者？', apply)
        else:
            await send_private(interaction, await apply(interaction))

    @app_commands.command(name='add', description='選取 Discord 成員並設定助理使用的稱呼')
    @app_commands.describe(member='選擇家庭伺服器內的成員', name='助理使用的稱呼，與 Discord 身分組分開')
    async def add(self, interaction: discord.Interaction, member: discord.Member, name: str):
        await self.begin(interaction)
        await self.manager.add_member(interaction, member, name, interaction.user)
        await send_private(interaction, f'已新增成員「{name.strip()}」，使用資格立即生效。')

    @app_commands.command(name='rename', description='修改助理使用的成員稱呼')
    async def rename(self, interaction: discord.Interaction, member: discord.Member, name: str):
        await self.begin(interaction)
        if member.guild.id != interaction.guild_id:
            raise LifeError('請選擇家庭伺服器的成員。')
        await self.commit(self.store.rename_family_member, interaction.guild_id,
                          interaction.user.id, member.id, name)
        await send_private(interaction, f'稱呼已改為「{name.strip()}」。')

    @app_commands.command(name='remove', description='檢查任務與款項後，確認移除成員使用資格並保留歷史')
    async def remove(self, interaction: discord.Interaction, member: discord.User):
        await self.begin(interaction)
        snapshot = self.store.family_snapshot()
        record = snapshot['members'].get(str(member.id))
        if not record or not record['active']:
            raise LifeError('這位使用者沒有有效的家庭成員資格。')
        blockers = await asyncio.to_thread(self.store.member_removal_blockers, member.id)
        if blockers['tasks'] or blockers['expenses']:
            raise LifeError('請先處理認領任務 ' + ', '.join(blockers['tasks']) +
                            '；並結清支出 ' + ', '.join(blockers['expenses']))
        async def apply(current):
            await require_manager(self.bot, self.manager, current)
            await self.commit(self.store.remove_family_member, current.guild_id,
                              current.user.id, member.id, snapshot['revision'])
            return f'已移除「{record["alias"]}」的使用資格，歷史紀錄已保留。'
        await self.ask(interaction, f'確認移除「{record["alias"]}」的使用資格？', apply)

    @app_commands.command(name='channel', description='確認替換家庭聊天頻道並立即生效')
    async def change_channel(self, interaction: discord.Interaction, channel: discord.TextChannel):
        await self.begin(interaction)
        await self.channel(interaction, channel)
        snapshot = self.store.family_snapshot()
        if snapshot['chat_channel_id'] == str(channel.id):
            await send_private(interaction, '這已經是目前的家庭聊天頻道。')
            return
        async def apply(current):
            await require_manager(self.bot, self.manager, current)
            await self.channel(current, channel)
            await self.commit(self.store.change_family_channel, current.guild_id,
                              current.user.id, channel.id, snapshot['revision'])
            return f'聊天頻道已改為 #{channel.name}，立即生效。'
        await self.ask(interaction, f'確認把家庭聊天頻道改為 #{channel.name}？', apply)

    @app_commands.command(name='reminders', description='設定提醒頻道、開關與台灣時間的安靜時段')
    @app_commands.describe(enabled='是否發送提醒', channel='提醒使用的家庭文字頻道',
                           quiet_start='HH:MM，例如 22:00；起訖都填 off 可清除',
                           quiet_end='HH:MM，例如 08:00；起訖都填 off 可清除')
    async def reminders(self, interaction: discord.Interaction, enabled: bool | None = None,
                        channel: discord.TextChannel | None = None,
                        quiet_start: str | None = None, quiet_end: str | None = None):
        await self.begin(interaction)
        snapshot = self.store.family_snapshot()
        changes = {}
        if enabled is not None:
            changes['enabled'] = enabled
        if channel is not None:
            await self.channel(interaction, channel)
            changes['channel_id'] = str(channel.id)
        for key, value in [('quiet_start', quiet_start), ('quiet_end', quiet_end)]:
            if value is not None:
                changes[key] = '' if value.casefold() == 'off' else value
        settings = {**snapshot['reminders'], **changes}
        self.store.validate_quiet_hours(settings['quiet_start'], settings['quiet_end'])
        if settings['enabled']:
            if not settings['channel_id']:
                raise LifeError('開啟提醒前請先指定提醒頻道。')
            target = self.bot.get_channel(int(settings['channel_id'])) or await self.bot.fetch_channel(int(settings['channel_id']))
            await self.channel(interaction, target)
        async def apply(current):
            await require_manager(self.bot, self.manager, current)
            if channel is not None:
                await self.channel(current, channel)
            await self.commit(self.store.configure_reminders, current.guild_id,
                              current.user.id, changes, snapshot['revision'])
            return '提醒設定已儲存，下一輪提醒會使用新設定。安靜時段以台灣時間計算。'
        before_channel = snapshot['reminders']['channel_id']
        if channel and before_channel and before_channel != str(channel.id):
            await self.ask(interaction, f'確認把提醒頻道改為 #{channel.name}？', apply)
        else:
            await send_private(interaction, await apply(interaction))

    @app_commands.command(name='guide', description='查看設定、日常使用與提醒的新手教學')
    async def guide(self, interaction: discord.Interaction):
        if not self.manager.in_household(interaction.guild_id):
            raise LifeError('請在家庭伺服器使用此指令。')
        life_command_mention = resource_manager.get_app_command_mention_by_name("life")
        guide = (
            f'輸入 {life_command_mention}，或按共用生活面板，就能使用按鈕和表單。\n'
            f'管理者：家庭設定 → 新增成員，直接選取 Discord 帳號並填稱呼。\n'
            f'家庭設定也能修改聊天頻道、提醒與安靜時段，或建立共用面板。\n\n'
            f'新增家事／採買：填名稱與數量，期限可留空或填「明天 18:00」。\n'
            f'批次採買：貼上「雞蛋2盒、牛奶1瓶」，確認清單後一起建立。\n'
            f'任務卡按「我來處理」後才能完成；採買完成才會入庫，而且只入庫一次。\n'
            f'我的分帳：選取成員，預覽分攤金額再確認。結清只是記錄付款人收到款項，不會轉帳。\n'
            f'庫存與食材：補貨、消耗、設定最低庫存與保存期限。\n'
            f'常用範本／週期家事：重複使用常見工作，或每天／每週自動建立待認領家事。\n\n'
            f'@助理描述需求，AI 會先整理成草稿；開啟私人確認卡後再套用。\n'
            f'分帳與表單是私人畫面；共同任務會顯示在設定的聊天頻道。\n'
            f'按鈕若過期，重新輸入 {life_command_mention}；待確認草稿會保留十分鐘。\n'
            f'管理者可從家庭設定查看狀態與操作紀錄。'
        )
        await send_private(interaction, embed=discord.Embed(title='LifeTogether 使用指南', description=guide))

    @app_commands.command(name='status', description='檢查家庭設定、頻道權限、資料儲存和 Discord 指令同步')
    async def status(self, interaction: discord.Interaction, retry_sync: bool = False):
        await self.begin(interaction)
        if retry_sync:
            await self.bot.sync_app_commands(force=True)
        embed = discord.Embed(title='LifeTogether 狀態')
        try:
            family = await asyncio.to_thread(self.store.family_snapshot)
            healthy = await asyncio.to_thread(self.store.storage_health)
            count = sum(member['active'] for member in family['members'].values())
            embed.add_field(name='家庭設定', value=f'有效成員 {count} 位', inline=False)
            embed.add_field(name='資料儲存', value='正常' if healthy else '需要檢查', inline=False)
            for label, channel_id in [('聊天頻道', family['chat_channel_id']), ('提醒頻道', family['reminders']['channel_id'])]:
                result = '尚未設定'
                if channel_id:
                    try:
                        target = self.bot.get_channel(int(channel_id)) or await self.bot.fetch_channel(int(channel_id))
                        await self.channel(interaction, target)
                        result = f'#{target.name}，必要權限完整'
                    except (LifeError, discord.HTTPException) as error:
                        result = str(error)[:400]
                embed.add_field(name=label, value=result, inline=False)
            reminders = family['reminders']
            quiet = f"{reminders['quiet_start']}–{reminders['quiet_end']}" if reminders['quiet_start'] else '未設定'
            embed.add_field(name='提醒', value=f"{'開啟' if reminders['enabled'] else '關閉'}，安靜時段 {quiet}（台灣時間）", inline=False)
        except Exception as error:
            Logger.warning(f'Family storage status failed: {type(error).__name__}')
            embed.add_field(name='資料儲存', value='讀取失敗，請檢查伺服器紀錄與備份。', inline=False)
        try:
            matched = await self.bot.command_sync.inspect_remote()
            result = '本機與 Discord 指令一致' if matched else '尚未一致，可加上 retry_sync True 重試'
        except discord.HTTPException:
            result = 'Discord 暫時無法查詢，可稍後重試'
        embed.add_field(name='指令同步', value=result, inline=False)
        await send_private(interaction, embed=embed)

    @app_commands.command(name='history', description='分頁查看成員與家庭設定的操作紀錄')
    async def history(self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1):
        await self.begin(interaction)
        snapshot = await asyncio.to_thread(self.store.family_snapshot)
        history = list(reversed(snapshot['history']))
        pages = max(1, (len(history) + 7) // 8)
        if page > pages:
            raise LifeError(f'目前共有 {pages} 頁。')
        lines = []
        for record in history[(page - 1) * 8:page * 8]:
            from src import life_present as show
            actions = {'family.setup': '初始化家庭', 'family.add': '新增成員', 'family.rename': '修改稱呼',
                       'family.remove': '停用成員', 'family.channel': '變更聊天頻道', 'family.reminders': '更新提醒設定'}
            details = '、'.join(f'{show.safe(k,40)}：{show.safe(v,120)}' for k,v in record['details'].items())[:380]
            lines.append(f"{show.display_time(record['at'])} · {actions.get(record['action'],record['action'])} · {show.name(self.store,record['actor'])}\n{details}")
        embed = discord.Embed(title='家庭操作紀錄', description='\n\n'.join(lines) or '尚無紀錄')
        embed.set_footer(text=f'第 {page}/{pages} 頁')
        await send_private(interaction, embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(FamilyAdminCog(bot))
