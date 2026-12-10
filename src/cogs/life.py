"""Discord UI, opt-in trip matching and periodic reminders."""
from __future__ import annotations
import asyncio, os, json
import discord
from discord import app_commands
from discord.ext import commands,tasks
from src.core.services import family_manager, resource_manager
from src.life_store import LifeError, parse_time, now, tool_actor_context
from src.utils import Logger
from src import life_present as show
from src.life_input import deadline
store = family_manager.life_store

def authorized(user, guild_id):
    return family_manager.in_household(guild_id) and family_manager.check_member(user)

async def reply(i: discord.Interaction, msg: str, view=None):
    options = {'ephemeral': True, 'allowed_mentions': discord.AllowedMentions.none()}
    if view is not None:
        options['view'] = view
    await i.followup.send(msg[:1900], **options)

class LifeCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot=bot
        store.ensure_product()
        from src.life_ui import register
        register(bot)
        self.reminder_loop.start()
    
    def cog_unload(self):
        self.reminder_loop.cancel()
    
    async def allowed(self, i: discord.Interaction):
        await i.response.defer(ephemeral=True)
        if not authorized(i.user, i.guild_id):await reply(i,'僅已登記的共同生活成員可以使用。');return False
        return True
    
    async def execute(self, i: discord.Interaction, fn,*args):
        if not await self.allowed(i):return
        try:
            def guarded():
                with tool_actor_context(str(i.user.id)):
                    return fn(*args)
            r=await asyncio.to_thread(guarded)
            if getattr(fn, '__name__', '') == 'transition':
                from src.life_ui import TaskView as ProductTaskView, after_change
                await i.followup.send(embed=show.task_card(store, r), view=ProductTaskView(self.bot, r, i.user.id), ephemeral=True)
                await after_change(self.bot, 'task_action', r)
            elif getattr(fn, '__name__', '') == 'settle':
                await i.followup.send(embed=show.expense_card(store, r), ephemeral=True)
            else:
                from src.life_ui import ListView
                mode = {'expenses': 'expenses', 'food_rescue': 'foods', 'consume_food': 'foods'}.get(getattr(fn, '__name__', ''))
                if mode:
                    view = ListView(self.bot, i.user.id, mode)
                    await i.followup.send(embed=view.card(), view=view, ephemeral=True)
                else:
                    life_command_mention = resource_manager.get_app_command_mention_by_name("life")
                    await reply(i, f'已儲存。可使用 {life_command_mention} 開啟生活面板查看最新資料。')
        except (LifeError,ValueError) as e:await reply(i,str(e))
    
    @app_commands.command(name='life_task',description='建立或查看共同生活任務')
    async def task(self,i:discord.Interaction,title:str='',kind:str='chore',place:str='',due:str='',item:str='',quantity:int=1,unit:str='',effort:int=1):
        if not await self.allowed(i):return
        try:
            if title:
                from src.life_input import deadline
                from src.life_ui import TaskView as ProductTaskView, after_change
                t=await asyncio.to_thread(store.execute_operation,str(i.user.id),'create_task',{'title':title,'kind':kind,'place':place,'due':deadline(due),'item':item,'quantity':quantity,'unit':unit,'effort':effort},'slash:'+str(i.id))
                await i.followup.send(embed=show.task_card(store,t),view=ProductTaskView(self.bot,t,i.user.id),ephemeral=True)
                await after_change(self.bot,'create_task',t)
            else:
                from src.life_ui import ListView
                view=ListView(self.bot,i.user.id,'tasks')
                await i.followup.send(embed=view.card(),view=view,ephemeral=True)
        except LifeError as e:await reply(i,str(e))
    
    @app_commands.command(name='life_action',description='認領、釋出、完成、取消任務')
    async def action(self,i:discord.Interaction,task_id:str,action:str):
        await self.execute(i,store.transition,str(i.user.id),task_id,action)
    
    @app_commands.command(name='life_trip',description='自願提供順路地點與回程時間，找出適合的任務')
    async def trip(self,i:discord.Interaction,places:str,until:str):
        if not await self.allowed(i):return
        try:
            rows=await asyncio.to_thread(store.trip,str(i.user.id),[p.strip() for p in places.replace('，', ',').replace('、', ',').split(',') if p.strip()],deadline(until,required=True))
            if not rows:await reply(i,'目前沒有符合地點與截止時間的未認領任務。')
            from src.life_ui import TaskView
            for t in rows:
                await i.followup.send(embed=show.task_card(store,t),view=TaskView(self.bot,t,i.user.id),ephemeral=True)
        except LifeError as e:await reply(i,str(e))
    
    @app_commands.command(name='life_available',description='自願提供空閒時間及可接受工作量')
    async def available(self,i:discord.Interaction,until:str,max_effort:int=3):
        if not await self.allowed(i):return
        try:
            end=deadline(until,required=True)
            await asyncio.to_thread(store.availability,str(i.user.id),end,max_effort)
            await reply(i,f'已記下你的空閒時間：{show.display_time(end)} 前，最多 {max_effort} 工作量。系統只提供建議，不會自動指派。')
        except LifeError as e:await reply(i,str(e))
    
    @app_commands.command(name='life_fair',description='建議適合的生活任務人選，不自動指派')
    async def fair(self,i:discord.Interaction,task_id:str):
        if not await self.allowed(i):return
        try:
            rows=await asyncio.to_thread(store.fair_candidates,store.resolve_task(task_id),{str(x) for x in family_manager.family_member_ids})
            card=show.embed('自願人選建議','\n'.join(f"{show.name(store,r['user_id'])} · 處理中工作量 {r['active_effort']} · 近七天完成 {r['last_7_days_effort']}" for r in rows)[:4000] or '目前沒有符合空閒時間與工作量的自願人選。')
            card.set_footer(text='只提供建議，由成員自行認領')
            await i.followup.send(embed=card,ephemeral=True)
        except LifeError as e:await reply(i,str(e))
    
    @app_commands.command(name='life_expense',description='進階分帳：稱呼、標註或 ID 以逗號分隔，包含自己')
    async def expense(self,i:discord.Interaction,title:str,amount:float,member_ids:str,task_id:str=''):
        if not await self.allowed(i):return
        try:
            from src.life_ui import DraftView
            e=await asyncio.to_thread(store.create_draft,str(i.user.id),'expense',{'title':title,'amount':amount,'member_ids':member_ids,'task_id':task_id})
            await i.followup.send(embed=show.draft_card(store,e),view=DraftView(self.bot,e),ephemeral=True)
        except LifeError as e:await reply(i,str(e))
    
    @app_commands.command(name='life_members',description='查看已登記的家庭成員')
    async def members(self,i:discord.Interaction):
        if not await self.allowed(i):return
        card=show.embed('家庭成員','\n'.join(show.name(store,x['id']) for x in store.active_members()) or '尚未登記成員')
        life_command_mention = resource_manager.get_app_command_mention_by_name("life")
        card.set_footer(text=f'新增或修改成員請從 {life_command_mention} → 家庭設定操作')
        await i.followup.send(embed=card,ephemeral=True)
    
    @app_commands.command(name='life_expenses',description='查看本人相關的共同支出紀錄')
    async def expenses(self,i:discord.Interaction):
        await self.execute(i,store.expenses)
    
    @app_commands.command(name='life_balances',description='查看本人未結清的應收與應付金額')
    async def balances(self,i:discord.Interaction):
        if not await self.allowed(i):return
        await i.followup.send(embed=show.dashboard_card(store,i.user.id),ephemeral=True)
    
    @app_commands.command(name='life_settle',description='付款人確認收到指定成員的款項，不會轉帳')
    async def settle(self,i:discord.Interaction,expense_id:str,debtor:discord.User):
        if not await self.allowed(i):return
        try:
            from src.life_ui import DraftView
            d=await asyncio.to_thread(store.create_draft,str(i.user.id),'settle',{'expense_id':expense_id,'debtor_id':str(debtor.id)})
            await i.followup.send(embed=show.draft_card(store,d),view=DraftView(self.bot,d),ephemeral=True)
        except LifeError as e:await reply(i,str(e))
    
    @app_commands.command(name='life_food',description='登記食材批次與保存期限')
    async def food(self,i:discord.Interaction,item:str,quantity:int,unit:str,expires:str):
        if not await self.allowed(i):return
        try:
            r=await asyncio.to_thread(store.execute_operation,str(i.user.id),'food_add',{'item':item,'quantity':quantity,'unit':unit,'expires':expires},'slash:'+str(i.id))
            await i.followup.send(embed=show.result_card(store,'food_add',r),ephemeral=True)
        except LifeError as error:await reply(i,str(error))
    
    @app_commands.command(name='life_food_check',description='查看即將到期或已過期的食材')
    async def food_check(self,i:discord.Interaction,days:int=3):
        await self.execute(i,store.food_rescue,max(0,min(days,30)))
    
    @app_commands.command(name='life_food_remove',description='記錄食材消耗或丟棄')
    async def food_remove(self,i:discord.Interaction,batch_id:str,quantity:int):
        await self.execute(i,store.consume_food,str(i.user.id),batch_id,quantity)
    
    @app_commands.command(name='life_threshold',description='設定庫存低於指定數量時提醒')
    async def threshold(self,i:discord.Interaction,item:str,minimum:int,place:str='',unit:str=''):
        await self.execute(i,store.threshold,item,minimum,place,unit)
    
    @app_commands.command(name='life_dashboard', description='查看待辦、本人認領、低庫存、即期食材與未結款')
    async def dashboard(self, i: discord.Interaction):
        if not await self.allowed(i):
            return
        from src.life_ui import HomeView
        await i.followup.send(embed=show.dashboard_card(store,i.user.id),view=HomeView(self.bot),ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name='life',description='開啟中文生活面板：任務、採買、分帳、食材與家庭設定')
    async def panel(self,i:discord.Interaction):
        from src.life_ui import open_home, failure
        try:
            await open_home(self.bot,i)
        except Exception as error: 
            await failure(i, error)

    @tasks.loop(minutes=1)
    async def reminder_loop(self):
        try:
            generated = await asyncio.to_thread(store.tick_schedules)
            if generated:
                from src.life_ui import after_change
                await after_change(self.bot,'batch_tasks',generated)
            settings = await asyncio.to_thread(store.reminder_delivery_settings)
            if settings is None:
                return
            channel_id = int(settings['channel_id'])
            channel = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
            if not isinstance(channel, discord.TextChannel) or not family_manager.in_household(channel.guild.id):
                return
            if str(channel.guild.id) != settings['guild_id']:
                return
            permissions = channel.permissions_for(channel.guild.me)
            if not permissions.view_channel or not permissions.send_messages:
                return
            for reminder_key, message in (await asyncio.to_thread(store.reminders))[:20]:
                # A setting changed while waiting on Discord must affect the next send.
                if await asyncio.to_thread(store.reminder_delivery_settings) != settings:
                    return
                from src.life_ui import HomeView
                await channel.send('LifeTogether 提醒：' + message,view=HomeView(self.bot), allowed_mentions=discord.AllowedMentions.none())
                await asyncio.to_thread(store.mark_reminder, reminder_key)
        except Exception as error:
            Logger.warning(f'[LifeTogether] reminder failed: {type(error).__name__}')
    
    @reminder_loop.before_loop
    async def before_reminder(self):
        Logger.info("Life reminder task waiting for ready!")
        await self.bot.wait_until_ready()
        Logger.info("Ready for life reminder task!")


async def setup(bot: commands.Bot):
    await bot.add_cog(LifeCog(bot))

