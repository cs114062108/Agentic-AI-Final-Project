"""Discord UI, opt-in trip matching and periodic reminders."""
from __future__ import annotations
import asyncio, os, json
import discord
from discord import app_commands
from discord.ext import commands,tasks
from src.core.services import family_manager
from src.life_store import LifeError, parse_time, now
from src.utils import Logger
store=family_manager.life_store

def authorized(user, guild_id):
    return family_manager.in_household(guild_id) and family_manager.check_member(user)
def fmt_task(t):
    return f"{t['id']} | {t['title']} | {t['status']} | {t['place'] or '不限地點'}"+(f" | {t['quantity']} {t['unit']}" if t['kind']=='shopping' else '')
async def reply(i,msg,view=None):
    options = {'ephemeral': True, 'allowed_mentions': discord.AllowedMentions.none()}
    if view is not None:
        options['view'] = view
    await i.followup.send(msg[:1900], **options)

class TaskView(discord.ui.View):
    def __init__(self,id):
        super().__init__(timeout=180);self.task_id=id
    async def act(self,i,action):
        if not authorized(i.user, i.guild_id):await i.response.send_message('非共同生活成員',ephemeral=True);return
        await i.response.defer(ephemeral=True)
        try:t=await asyncio.to_thread(store.transition,str(i.user.id),self.task_id,action);await reply(i,fmt_task(t))
        except LifeError as e:await reply(i,str(e))
    @discord.ui.button(label='認領',style=discord.ButtonStyle.primary)
    async def claim(self,i:discord.Interaction,b:discord.ui.Button):await self.act(i,'claim')
    @discord.ui.button(label='完成',style=discord.ButtonStyle.success)
    async def complete(self,i:discord.Interaction,b:discord.ui.Button):await self.act(i,'complete')
    @discord.ui.button(label='釋出',style=discord.ButtonStyle.secondary)
    async def release(self,i:discord.Interaction,b:discord.ui.Button):await self.act(i,'release')

class LifeCog(commands.Cog):
    def __init__(self,bot):self.bot=bot;self.reminder_loop.start()
    def cog_unload(self):self.reminder_loop.cancel()
    async def allowed(self,i):
        await i.response.defer(ephemeral=True)
        if not authorized(i.user, i.guild_id):await reply(i,'僅已登記的共同生活成員可以使用。');return False
        return True
    async def execute(self,i,fn,*args):
        if not await self.allowed(i):return
        try:
            r=await asyncio.to_thread(fn,*args)
            await reply(i,json.dumps(r,ensure_ascii=False,indent=2) if r is not None else '已儲存')
        except (LifeError,ValueError) as e:await reply(i,str(e))
    @app_commands.command(name='life_task',description='建立或查看共同生活任務')
    async def task(self,i:discord.Interaction,title:str='',kind:str='chore',place:str='',due:str='',item:str='',quantity:int=1,unit:str='',effort:int=1):
        if not await self.allowed(i):return
        try:
            if title:
                t=await asyncio.to_thread(store.create_task,str(i.user.id),title,kind,place,due,item,quantity,unit,effort);await reply(i,fmt_task(t),TaskView(t['id']))
            else:
                rows=await asyncio.to_thread(store.list_tasks);await reply(i,'\n'.join(fmt_task(t) for t in rows) or '目前沒有未完成任務')
        except LifeError as e:await reply(i,str(e))
    @app_commands.command(name='life_action',description='認領、釋出、完成、取消任務')
    async def action(self,i:discord.Interaction,task_id:str,action:str):await self.execute(i,store.transition,str(i.user.id),task_id,action)
    @app_commands.command(name='life_trip',description='自願提供順路地點與回程時間，找出適合的任務')
    async def trip(self,i:discord.Interaction,places:str,until:str):
        if not await self.allowed(i):return
        try:
            rows=await asyncio.to_thread(store.trip,str(i.user.id),[p.strip() for p in places.split(',') if p.strip()],until)
            if not rows:await reply(i,'目前沒有符合地點與截止時間的未認領任務。')
            for t in rows:await reply(i,fmt_task(t),TaskView(t['id']))
        except LifeError as e:await reply(i,str(e))
    @app_commands.command(name='life_available',description='自願提供空閒時間及可接受工作量')
    async def available(self,i:discord.Interaction,until:str,max_effort:int=3):await self.execute(i,store.availability,str(i.user.id),until,max_effort)
    @app_commands.command(name='life_fair',description='建議適合的生活任務人選，不自動指派')
    async def fair(self,i:discord.Interaction,task_id:str):await self.execute(i,store.fair_candidates,task_id,{str(x) for x in family_manager.family_member_ids})
    @app_commands.command(name='life_expense',description='確認登記共同支出；成員 ID 以逗號分隔，包含自己')
    async def expense(self,i:discord.Interaction,title:str,amount:float,member_ids:str,task_id:str=''):
        if not await self.allowed(i):return
        try:
            ids=[x.strip() for x in member_ids.split(',') if x.strip()]
            if not set(ids)<={str(x) for x in family_manager.family_member_ids}:raise LifeError('包含非成員 ID')
            e=await asyncio.to_thread(store.expense,str(i.user.id),title,amount,ids,task_id);await reply(i,json.dumps(e,ensure_ascii=False,indent=2))
        except LifeError as e:await reply(i,str(e))
    @app_commands.command(name='life_members',description='查看共同生活成員與 ID')
    async def members(self,i:discord.Interaction):await self.execute(i,lambda:[{'id':str(x['id']),'name':str(x.get('alias') or x.get('role') or x.get('display_name') or x.get('name'))} for x in family_manager.family_member_datas])
    @app_commands.command(name='life_expenses',description='查看共同支出紀錄與 ID')
    async def expenses(self,i:discord.Interaction):await self.execute(i,store.expenses)
    @app_commands.command(name='life_balances',description='查看共同支出未結清淨額（新台幣分）')
    async def balances(self,i:discord.Interaction):await self.execute(i,store.balances)
    @app_commands.command(name='life_settle',description='付款人確認收到指定成員的款項，不會轉帳')
    async def settle(self,i:discord.Interaction,expense_id:str,debtor:discord.User):await self.execute(i,store.settle,str(i.user.id),expense_id,str(debtor.id))
    @app_commands.command(name='life_food',description='登記食材批次與保存期限')
    async def food(self,i:discord.Interaction,item:str,quantity:int,unit:str,expires:str):await self.execute(i,store.add_food,str(i.user.id),item,quantity,unit,expires)
    @app_commands.command(name='life_food_check',description='查看即將到期或已過期的食材')
    async def food_check(self,i:discord.Interaction,days:int=3):await self.execute(i,store.food_rescue,max(0,min(days,30)))
    @app_commands.command(name='life_food_remove',description='記錄食材消耗或丟棄')
    async def food_remove(self,i:discord.Interaction,batch_id:str,quantity:int):await self.execute(i,store.consume_food,str(i.user.id),batch_id,quantity)
    @app_commands.command(name='life_threshold',description='設定庫存低於指定數量時提醒')
    async def threshold(self,i:discord.Interaction,item:str,minimum:int,place:str='',unit:str=''):await self.execute(i,store.threshold,item,minimum,place,unit)
    @app_commands.command(name='life_dashboard', description='查看待辦、本人認領、低庫存、即期食材與未結款')
    async def dashboard(self, i: discord.Interaction):
        if not await self.allowed(i):
            return
        snapshot = await asyncio.to_thread(store.dashboard, i.user.id)
        embed = discord.Embed(title='LifeTogether 生活總覽')
        sections = [
            ('待認領任務', snapshot['open_tasks'], lambda t: fmt_task(t)),
            ('本人認領任務', snapshot['my_tasks'], lambda t: fmt_task(t)),
            ('低庫存', snapshot['low_stock'], lambda t: f"{t['item']} {t['amount']} {t['unit']}，最低 {t['minimum']}"),
            ('三天內到期與已過期食材', snapshot['foods'],
             lambda f: f"{f['item']} {f['quantity']} {f['unit']} · {f['expires']}" + (' · 已過期' if parse_time(f['expires']) <= now() else '')),
        ]
        for title, rows, render in sections:
            content = '\n'.join(render(row)[:160] for row in rows[:5]) or '目前沒有'
            embed.add_field(name=f'{title}（{len(rows)}）', value=content[:1000], inline=False)
        embed.add_field(name='本人未結款', value=f"應收 NT${snapshot['receivable'] / 100:.2f} · 應付 NT${snapshot['payable'] / 100:.2f}", inline=False)
        await i.followup.send(embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @tasks.loop(minutes=1)
    async def reminder_loop(self):
        try:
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
                await channel.send('LifeTogether 提醒：' + message, allowed_mentions=discord.AllowedMentions.none())
                await asyncio.to_thread(store.mark_reminder, reminder_key)
        except Exception as error:
            Logger.warning(f'[LifeTogether] reminder failed: {type(error).__name__}')
    @reminder_loop.before_loop
    async def before_reminder(self):await self.bot.wait_until_ready()

async def setup(bot):await bot.add_cog(LifeCog(bot))
