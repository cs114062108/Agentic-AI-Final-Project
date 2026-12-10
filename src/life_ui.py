"""Discord-native product interface. Every callback rechecks the live household."""
from __future__ import annotations

import asyncio
import re
from uuid import uuid4

import discord
from discord.ext import commands

from src.life_store import LifeError, now, TZ, parse_time
from src.life_input import deadline, shopping_lines
from src import life_present as show
from src.utils import Logger

def r_manager():
    from src.core.services import resource_manager
    return resource_manager

def manager():
    from src.core.services import family_manager
    return family_manager


def store():
    return manager().life_store


async def permitted(bot, interaction: discord.Interaction, *, admin=False):
    from src.family_access import require_manager
    m = manager()
    if admin:
        await require_manager(bot, m, interaction)
    elif not m.in_household(interaction.guild_id) or not m.check_member(interaction.user):
        raise LifeError('請在家庭伺服器以已登記成員身分操作；可請管理者從家庭設定新增你。')


async def send(interaction: discord.Interaction, content=None, *, embed=None, view=None):
    if isinstance(content, str):
        content = content[:1900]
    options = {'ephemeral': True, 'allowed_mentions': discord.AllowedMentions.none()}
    if embed is not None:
        options['embed'] = embed
    if view is not None:
        options['view'] = view
    if interaction.response.is_done():
        return await interaction.followup.send(content, wait=True, **options)
    await interaction.response.send_message(content, **options)
    return await interaction.original_response()


async def failure(interaction: discord.Interaction, error):
    if isinstance(error, (LifeError, ValueError)):
        await send(interaction, str(error))
    else:
        Logger.warning(f'生活介面操作失敗：{type(error).__name__}: {error}')
        await send(interaction, '暫時無法完成操作。請從生活面板重新開啟；已儲存的資料會保留。')


class GuardedView(discord.ui.View):
    def __init__(self, bot, actor=None, *, timeout=600):
        super().__init__(timeout=timeout)
        self.bot, self.actor = bot, str(actor) if actor is not None else None

    async def interaction_check(self, interaction: discord.Interaction):
        try:
            await permitted(self.bot, interaction)
            if self.actor is not None and self.actor != str(interaction.user.id):
                raise LifeError('這是其他成員的私人操作，請從生活面板開啟自己的畫面。')
            return True
        except LifeError as error:
            await send(interaction, str(error))
            return False

    async def on_error(self, interaction: discord.Interaction, error, item):
        await failure(interaction, error)

    def action(self, label, callback, *, style=discord.ButtonStyle.secondary, row=None, custom_id=None):
        button = discord.ui.Button(label=label, style=style, row=row,
                                   custom_id=custom_id or 'lt:temporary:' + uuid4().hex)
        async def checked(interaction):
            try:
                if await self.interaction_check(interaction):
                    await callback(interaction)
            except Exception as error:
                await failure(interaction, error)
        button.callback = checked
        self.add_item(button)
        return button


def home_card():
    s = store()
    tasks = s.list_tasks()
    with s.state() as state:
        low_count = sum(state['stock'].get(k, {}).get('amount', 0) < t['minimum'] for k, t in state['thresholds'].items())
    card = show.embed('LifeTogether · 家庭生活面板', '從按鈕開始，也可以 @助理說一句話，讓 AI 先幫你填好草稿。')
    card.add_field(name='共同任務', value=f"待認領 {sum(t['status'] == 'OPEN' for t in tasks)} 件 · 處理中 {sum(t['status'] == 'CLAIMED' for t in tasks)} 件", inline=False)
    card.add_field(name='庫存提醒', value=f'{low_count} 個品項低於設定數量' if low_count else '目前沒有低庫存品項', inline=False)
    card.set_footer(text='共用入口 · 個人待辦、帳款與表單會以私人畫面開啟')
    return card


class HomeView(GuardedView):
    def __init__(self, bot):
        super().__init__(bot, timeout=None)
        choices = [
            ('新增家事', 'chore', 0), ('新增採買', 'shopping', 0), ('批次採買', 'batch', 0),
            ('我的待辦', 'mine', 0), ('共同任務', 'tasks', 1), ('庫存與食材', 'inventory', 1),
            ('我的分帳', 'expenses', 1), ('常用範本', 'templates', 1), ('週期家事', 'schedules', 1),
            ('家庭設定', 'settings', 2), ('重新整理', 'refresh', 2), ('待確認草稿', 'drafts', 2),
        ]
        for label, action, row in choices:
            async def callback(i, selected=action):
                await self.open(i, selected)
            self.action(label, callback, row=row, custom_id='lt:v1:home:' + action,
                        style=discord.ButtonStyle.primary if action in ('chore', 'shopping') else discord.ButtonStyle.secondary)

    async def open(self, i, action):
        await permitted(self.bot, i)
        if action in ('chore', 'shopping', 'batch'):
            return await i.response.send_modal(ActionForm(self.bot, i.user.id, action))
        if action == 'refresh':
            return await i.response.edit_message(embed=home_card(), view=HomeView(self.bot))
        if action == 'settings':
            await permitted(self.bot, i, admin=True)
            return await send(i, embed=settings_card(), view=SettingsView(self.bot, i.user.id))
        if action == 'drafts':
            with store().state() as state:
                rows = [d for d in state.get('drafts', {}).values()
                        if d['actor'] == str(i.user.id) and d['status'] == 'pending' and parse_time(d['expires']) > now()]
            if not rows:
                return await send(i, '目前沒有待確認的草稿。')
            await i.response.defer(ephemeral=True)
            for draft in rows[:5]:
                await send(i, embed=show.draft_card(store(), draft), view=DraftView(self.bot, draft))
            return
        await i.response.defer(ephemeral=True)
        mode = 'stock' if action == 'inventory' else action
        view = ListView(self.bot, i.user.id, mode)
        await send(i, embed=view.card(), view=view)


class TaskButton(discord.ui.DynamicItem[discord.ui.Button],
                 template=r'lt:v1:task:(?P<task_id>[0-9a-f]{12}):(?P<action>claim|complete|release|cancel)'):
    def __init__(self, task_id, action):
        labels = {'claim': '我來處理', 'complete': '完成', 'release': '交回待認領', 'cancel': '取消任務'}
        style = {'claim': discord.ButtonStyle.primary, 'complete': discord.ButtonStyle.success,
                 'release': discord.ButtonStyle.secondary, 'cancel': discord.ButtonStyle.danger}[action]
        super().__init__(discord.ui.Button(label=labels[action], style=style,
                                           custom_id=f'lt:v1:task:{task_id}:{action}'))
        self.task_id, self.action_name = task_id, action

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match['task_id'], match['action'])

    async def callback(self, interaction):
        try:
            await permitted(interaction.client, interaction)
            await interaction.response.defer(ephemeral=True)
            payload = {'task_id': self.task_id, 'action': self.action_name}
            if self.action_name == 'cancel':
                task = next(t for t in store().list_tasks('ALL') if t['id'] == self.task_id)
                if task['owner'] != str(interaction.user.id):
                    raise LifeError('只有任務建立者可以取消任務。')
                draft = await asyncio.to_thread(store().create_draft, str(interaction.user.id), 'task_action', payload)
                return await send(interaction, embed=show.draft_card(store(), draft), view=DraftView(interaction.client, draft))
            result = await asyncio.to_thread(store().execute_operation, str(interaction.user.id), 'task_action', payload,
                                             'interaction:' + str(interaction.id))
            await send(interaction, embed=show.task_card(store(), result), view=TaskView(interaction.client, result, interaction.user.id))
            await after_change(interaction.client, 'task_action', result)
            if interaction.message:
                try:
                    await interaction.edit_original_response(embed=show.task_card(store(), result), view=TaskView(interaction.client, result))
                except discord.HTTPException:
                    pass
        except Exception as error:
            await failure(interaction, error)


class TaskView(GuardedView):
    def __init__(self, bot, task, actor=None):
        super().__init__(bot, actor, timeout=None)
        if task['status'] == 'OPEN':
            self.add_item(TaskButton(task['id'], 'claim'))
        elif task['status'] == 'CLAIMED' and (actor is None or task['assignee'] == str(actor)):
            self.add_item(TaskButton(task['id'], 'complete'))
            self.add_item(TaskButton(task['id'], 'release'))
        if task['status'] in ('OPEN', 'CLAIMED') and (actor is None or task['owner'] == str(actor)):
            self.add_item(TaskButton(task['id'], 'cancel'))
        # Secondary actions live only on an actor-bound private detail view.
        if actor is not None:
            async def template(i: discord.Interaction):
                await i.response.send_modal(TemplateForm(bot, i.user.id, task))
            self.action('存成常用範本', template)
            if task['status'] == 'DONE' and task['kind'] == 'shopping' and task.get('assignee') == str(actor):
                async def expense(i: discord.Interaction):
                    await i.response.send_modal(ExpenseForm(bot, i.user.id, task_id=task['id'], title=task['title']))
                self.action('登記這筆採買支出', expense)


class DraftButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r'lt:v1:draft:(?P<draft_id>[0-9a-f]{12}):(?P<revision>\d+):(?P<action>confirm|cancel|edit)'):
    def __init__(self, draft_id, revision, action):
        super().__init__(discord.ui.Button(
            label={'confirm': '確認送出', 'cancel': '取消', 'edit': '修改內容'}[action],
            style=discord.ButtonStyle.success if action == 'confirm' else discord.ButtonStyle.secondary,
            custom_id=f'lt:v1:draft:{draft_id}:{revision}:{action}'))
        self.draft_id, self.revision, self.action_name = draft_id, int(revision), action

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item, match):
        return cls(match['draft_id'], match['revision'], match['action'])

    async def callback(self, i: discord.Interaction):
        try:
            await permitted(i.client, i)
            draft = store().get_draft(str(i.user.id), self.draft_id)
            if self.action_name == 'edit':
                if draft.get('revision', 0) != self.revision or draft['status'] != 'pending':
                    raise LifeError('草稿已更新或完成，請使用最新畫面。')
                if draft['operation'] == 'expense':
                    return await i.response.send_modal(ExpenseForm(i.client, i.user.id, draft=draft))
                if draft['operation'] == 'schedule_create':
                    return await i.response.send_modal(ScheduleForm(i.client, i.user.id, draft=draft))
                kind = {'create_task': 'shopping' if draft['payload'].get('kind') == 'shopping' else 'chore',
                        'batch_tasks': 'batch', 'food_remove': 'consume', 'stock_adjust': 'stock',
                        'food_add': 'food', 'threshold': 'threshold'}.get(draft['operation'])
                if not kind:
                    raise LifeError('這份草稿請先取消，再從生活面板重新填寫。')
                return await i.response.send_modal(ActionForm(i.client, i.user.id, kind, draft['payload'], draft))
            await i.response.defer(ephemeral=True)
            result = await asyncio.to_thread(store().finish_draft, str(i.user.id), self.draft_id,
                                             cancel=self.action_name == 'cancel', expected_revision=self.revision)
            card = show.embed('已取消', '這份草稿沒有套用。') if self.action_name == 'cancel' else show.result_card(store(), draft['operation'], result)
            if i.message:
                try:
                    await i.edit_original_response(embed=card, view=None)
                except discord.HTTPException:
                    pass
            view = TaskView(i.client, result, i.user.id) if draft['operation'] in ('create_task', 'task_action') and result else None
            await send(i, embed=card, view=view)
            if self.action_name == 'confirm':
                await after_change(i.client, draft['operation'], result)
        except Exception as error:
            await failure(i, error)


class DraftView(discord.ui.View):
    def __init__(self, bot: commands.Bot, draft):
        super().__init__(timeout=None)
        actions = ('confirm', 'edit', 'cancel') if draft['operation'] in (
            'create_task', 'expense', 'batch_tasks', 'food_add', 'food_remove', 'stock_adjust', 'threshold', 'schedule_create') else ('confirm', 'cancel')
        for action in actions:
            self.add_item(DraftButton(draft['id'], draft.get('revision', 0), action))


class BaseForm(discord.ui.Modal):
    def __init__(self, bot: commands.Bot, actor, title):
        super().__init__(title=title, timeout=600, custom_id='lt:form:' + uuid4().hex)
        self.bot, self.actor, self.nonce = bot, str(actor), uuid4().hex
        self.fields = {}

    def text(self, key, label, default='', *, required=True, paragraph=False, hint=None):
        item = discord.ui.TextInput(default=str('' if default is None else default), required=required,
                                    style=discord.TextStyle.paragraph if paragraph else discord.TextStyle.short,
                                    max_length=4000 if paragraph else 200, placeholder=hint)
        self.add_item(discord.ui.Label(text=label, component=item))
        self.fields[key] = item
        return item

    def choice(self, key, label, choices, default=None):
        item = discord.ui.Select(options=[discord.SelectOption(label=str(label_)[:100], value=str(value),
                                                              default=str(value) == str(default)) for label_, value in choices])
        self.add_item(discord.ui.Label(text=label, component=item))
        self.fields[key] = item
        return item

    def value(self, key, fallback=''):
        field = self.fields.get(key)
        if field is None:
            return fallback
        if isinstance(field, discord.ui.Select):
            return field.values[0] if field.values else next((o.value for o in field.options if o.default), fallback)
        return str(field.value).strip()

    async def authorize(self, i: discord.Interaction, *, admin=False):
        await permitted(self.bot, i, admin=admin)
        if self.actor != str(i.user.id):
            raise LifeError('只能送出自己的表單。')

    async def on_error(self, interaction: discord.Interaction, error):
        await failure(interaction, error)

    async def finish(self, i: discord.Interaction, operation, payload, *, confirmation=False, draft=None):
        await self.authorize(i)
        await i.response.defer(ephemeral=True)
        if draft:
            updated = await asyncio.to_thread(store().update_draft, self.actor, draft['id'], payload, draft.get('revision', 0))
            return await send(i, embed=show.draft_card(store(), updated), view=DraftView(self.bot, updated))
        if confirmation:
            prepared = await asyncio.to_thread(store().create_draft, self.actor, operation, payload)
            return await send(i, embed=show.draft_card(store(), prepared), view=DraftView(self.bot, prepared))
        result = await asyncio.to_thread(store().execute_operation, self.actor, operation, payload, self.nonce)
        view = TaskView(self.bot, result, self.actor) if operation == 'create_task' else None
        await send(i, embed=show.result_card(store(), operation, result), view=view)
        await after_change(self.bot, operation, result)


class ActionForm(BaseForm):
    def __init__(self, bot, actor, kind, prefill=None, draft=None):
        titles = {'chore': '新增家事', 'shopping': '新增採買', 'batch': '批次採買',
                  'stock': '庫存增減', 'food': '登記食材', 'consume': '食材消耗／丟棄',
                  'threshold': '低庫存提醒'}
        super().__init__(bot, actor, titles[kind])
        p = prefill or {}
        self.kind, self.prefill, self.draft = kind, p, draft
        if kind in ('chore', 'shopping'):
            if kind == 'shopping':
                self.text('item', '想買什麼？', p.get('item', ''))
                self.text('quantity', '數量', p.get('quantity', 1))
                self.text('unit', '單位', p.get('unit', '個'))
            else:
                self.text('title', '要做什麼？', p.get('title', ''))
            self.text('due', '期限（選填）', show.display_time(p['due']) if p.get('due') else '',
                      required=False, hint='不填＝不指定；也可填「明天 18:00」')
            self.text('place', '地點（選填）', p.get('place', ''), required=False)
        elif kind == 'batch':
            value = '\n'.join(f"{r['item']} | {r.get('quantity', 1)} | {r.get('unit', '個')}" for r in p.get('items', []))
            self.text('items', '每行一個品項，也可用頓號分隔', value, paragraph=True,
                      hint='雞蛋 2 盒\n牛奶 1 瓶\n衛生紙 3 包')
        elif kind == 'stock':
            self.text('item_name', '品項', p.get('item_name', ''))
            self.text('amount', '增減數量（消耗用負數）', p.get('amount', 1))
            self.text('unit', '單位', p.get('unit', '個'))
        elif kind == 'food':
            self.text('item', '食材', p.get('item', ''))
            self.text('quantity', '數量', p.get('quantity', 1))
            self.text('unit', '單位', p.get('unit', '份'))
            self.text('expires', '包裝標示的保存期限', show.display_time(p['expires']) if p.get('expires') else '',
                      hint='例如 2026/12/12 或「後天 18:00」')
        elif kind == 'consume':
            self.text('quantity', '本次消耗／丟棄數量', p.get('quantity', 1))
        elif kind == 'threshold':
            self.text('item', '品項', p.get('item', ''))
            self.text('minimum', '最低庫存（0 表示不提醒不足）', p.get('minimum', 1))
            self.text('unit', '單位', p.get('unit', '個'))
            self.text('place', '常去的採買地點（選填）', p.get('place', ''), required=False)

    def integer(self, key):
        value = self.value(key)
        if not re.fullmatch(r'-?\d+', value):
            raise LifeError('數量請填整數，例如 2；庫存消耗可填 -1。')
        return int(value)

    async def on_submit(self, i):
        try:
            p, kind = self.prefill, self.kind
            if kind in ('chore', 'shopping'):
                data = {'kind': 'shopping' if kind == 'shopping' else p.get('kind', 'chore'),
                        'title': self.value('title') if kind == 'chore' else '採買：' + self.value('item'),
                        'due': deadline(self.value('due')), 'place': self.value('place')}
                if kind == 'shopping':
                    data.update(item=self.value('item'), quantity=self.integer('quantity'), unit=self.value('unit'))
                await self.finish(i, 'create_task', data, draft=self.draft)
            elif kind == 'batch':
                await self.finish(i, 'batch_tasks', {'items': shopping_lines(self.value('items'))}, confirmation=True, draft=self.draft)
            elif kind == 'stock':
                await self.finish(i, 'stock_adjust', {'item_name': self.value('item_name'), 'amount': self.integer('amount'),
                                                       'unit': self.value('unit')}, draft=self.draft)
            elif kind == 'food':
                await self.finish(i, 'food_add', {'item': self.value('item'), 'quantity': self.integer('quantity'),
                                                 'unit': self.value('unit'), 'expires': deadline(self.value('expires'), required=True)},
                                  draft=self.draft)
            elif kind == 'consume':
                await self.finish(i, 'food_remove', {'batch_id': p.get('batch_id') or p['id'], 'quantity': self.integer('quantity')}, draft=self.draft)
            elif kind == 'threshold':
                await self.finish(i, 'threshold', {'item': self.value('item'), 'minimum': self.integer('minimum'),
                                                  'unit': self.value('unit'), 'place': self.value('place')}, draft=self.draft)
        except Exception as error:
            await failure(i, error)


class ExpenseForm(BaseForm):
    def __init__(self, bot, actor, task_id='', title='', draft=None):
        super().__init__(bot, actor, '記一筆共同支出')
        p = draft['payload'] if draft else {}
        self.task_id, self.draft = p.get('task_id', task_id), draft
        self.text('title', '支出名稱', p.get('title', title))
        self.text('amount', '總金額（新台幣）', p.get('amount', ''), hint='例如 100 或 100.50')
        defaults = p.get('member_ids', [str(actor)])
        selector = discord.ui.UserSelect(placeholder='選取分攤成員（需包含你本人）', min_values=1, max_values=25,
                                         required=True, default_values=[discord.Object(id=int(u)) for u in defaults])
        self.add_item(discord.ui.Label(text='分攤成員', component=selector))
        self.people = selector

    async def on_submit(self, i):
        try:
            people = [str(u.id) for u in self.people.values]
            if not people:
                raise LifeError('請選取分攤成員，並包含你本人。')
            await self.finish(i, 'expense', {'title': self.value('title'), 'amount': self.value('amount'),
                                             'member_ids': people, 'task_id': self.task_id},
                              confirmation=True, draft=self.draft)
        except Exception as error:
            await failure(i, error)


class TemplateForm(BaseForm):
    def __init__(self, bot, actor, task):
        super().__init__(bot, actor, '存成常用範本')
        self.task = {k: task[k] for k in ('title', 'kind', 'place', 'item', 'quantity', 'unit', 'effort') if k in task}
        self.text('name', '範本名稱', task['title'])

    async def on_submit(self, i):
        try:
            await self.finish(i, 'template_create', {'name': self.value('name'), 'task': self.task})
        except Exception as error:
            await failure(i, error)


class ScheduleForm(BaseForm):
    def __init__(self, bot, actor, draft=None):
        super().__init__(bot, actor, '新增週期家事')
        self.draft = draft
        p = draft['payload'] if draft else {}
        self.text('title', '家事名稱', p.get('title', ''))
        self.choice('frequency', '多久建立一次？', [('每天', 'daily'), ('每週', 'weekly')], p.get('frequency', 'weekly'))
        self.choice('weekday', '星期（每天模式會忽略）', [(x, n) for n, x in enumerate(['一', '二', '三', '四', '五', '六', '日'])], p.get('weekday', now().astimezone(TZ).weekday()))
        self.text('clock', '建立時間（台灣時間）', p.get('clock', '18:00'))
        self.text('place', '地點（選填）', p.get('place', ''), required=False)

    async def on_submit(self, i):
        try:
            await self.finish(i, 'schedule_create', {'title': self.value('title'), 'frequency': self.value('frequency'),
                                                     'clock': self.value('clock'), 'weekday': int(self.value('weekday')),
                                                     'place': self.value('place')}, draft=self.draft)
        except Exception as error:
            await failure(i, error)


class ListView(GuardedView):
    def __init__(self, bot, actor, mode, page=0, *, manager_mode=False):
        super().__init__(bot, actor)
        self.manager_mode = manager_mode
        self.mode, self.page = mode, max(0, page)
        self.rows = self.items()
        self.page = min(self.page, max(0, (len(self.rows) - 1) // 5))
        current = self.rows[self.page * 5:(self.page + 1) * 5]
        if current:
            selector = discord.ui.Select(placeholder='選取一筆，開啟詳細資料與操作', options=[
                discord.SelectOption(label=self.label(row)[:100], value=str(index)) for index, row in enumerate(current)])
            async def selected(i):
                await self.details(i, current[int(selector.values[0])])
            selector.callback = selected
            self.add_item(selector)
        for text, shift in [('上一頁', -1), ('下一頁', 1)]:
            async def page_callback(i: discord.Interaction, delta=shift):
                target = ListView(bot, actor, mode, self.page + delta, manager_mode=self.manager_mode)
                await i.response.edit_message(embed=target.card(), view=target)
            b = self.action(text, page_callback, row=1)
            b.disabled = not (0 <= self.page + shift < max(1, (len(self.rows) + 4) // 5))
        async def refresh(i: discord.Interaction):
            target = ListView(bot, actor, mode, self.page, manager_mode=self.manager_mode)
            await i.response.edit_message(embed=target.card(), view=target)
        self.action('重新整理', refresh, row=1)
        async def home(i: discord.Interaction):
            await i.response.edit_message(embed=home_card(), view=HomeView(bot))
        self.action('生活面板', home, row=1)
        if mode in ('tasks', 'tasks_done'):
            async def history(i: discord.Interaction):
                target = ListView(bot, actor, 'tasks_done' if mode == 'tasks' else 'tasks')
                await i.response.edit_message(embed=target.card(), view=target)
            self.action('已完成紀錄' if mode == 'tasks' else '進行中', history, row=2)
        if mode == 'stock':
            async def add(i: discord.Interaction):
                await i.response.send_modal(ActionForm(bot, actor, 'stock'))
            self.action('庫存增減', add, row=2)
            for label, target_mode in [('食材保存', 'foods'), ('低庫存', 'low')]:
                async def switch(i: discord.Interaction, target=target_mode):
                    view = ListView(bot, actor, target)
                    await i.response.edit_message(embed=view.card(), view=view)
                self.action(label, switch, row=2)
        if mode in ('foods', 'expenses', 'schedules'):
            async def add(i: discord.Interaction):
                form = ActionForm(bot, actor, 'food') if mode == 'foods' else ExpenseForm(bot, actor) if mode == 'expenses' else ScheduleForm(bot, actor)
                await i.response.send_modal(form)
            self.action({'foods': '登記食材', 'expenses': '記一筆支出', 'schedules': '新增週期家事'}[mode], add, row=2, style=discord.ButtonStyle.primary)

    def items(self):
        s, mode = store(), self.mode
        if mode in ('tasks', 'tasks_done', 'mine'):
            rows = s.list_tasks('DONE' if mode == 'tasks_done' else 'ACTIVE')
            return [t for t in rows if mode != 'mine' or (t['status'] == 'CLAIMED' and t['assignee'] == self.actor)]
        if mode == 'stock':
            return list(s.inventory()[0].values())
        if mode == 'foods':
            with s.state() as state:
                return sorted([f for f in state['foods'].values() if f['quantity'] > 0], key=lambda f: f['expires'])
        if mode == 'expenses':
            return list(reversed(s.expenses()))
        if mode == 'low':
            return s.dashboard(self.actor)['low_stock']
        return list(s.product_snapshot()[{'templates': 'templates', 'schedules': 'schedules'}[mode]].values())

    def label(self, row):
        if self.mode in ('tasks', 'tasks_done', 'mine'):
            return row['title'] + ' · ' + show.STATUS[row['status']]
        if self.mode == 'stock':
            return f"{row['item_name']} · {row['amount']} {row['unit']}"
        if self.mode == 'expenses':
            return row['title'] + ' · ' + show.money(row['cents'])
        if self.mode == 'foods':
            return row['item'] + ' · ' + show.display_time(row['expires'])
        if self.mode == 'low':
            return f"{row['item']} · {row['amount']}/{row['minimum']} {row['unit']}"
        if self.mode == 'schedules':
            return row['title'] + (' · 已暫停' if row['paused'] else ' · ' + show.display_time(row['next_run']))
        return row['name']

    def card(self):
        titles = {'tasks': '共同任務', 'tasks_done': '已完成任務', 'mine': '我的待辦', 'stock': '共同庫存',
                  'foods': '食材保存', 'expenses': '共同分帳', 'low': '低庫存', 'templates': '常用範本', 'schedules': '週期家事'}
        card = show.embed(titles[self.mode], '\n'.join(show.safe(self.label(r), 300) for r in self.rows[self.page * 5:(self.page + 1) * 5]) or '目前沒有資料。')
        if self.mode == 'expenses':
            balance = store().dashboard(self.actor)
            card.add_field(name='你的未結款', value=f"應收 {show.money(balance['receivable'])} · 應付 {show.money(balance['payable'])}")
        if self.mode == 'schedules':
            card.add_field(name='建立規則', value='依台灣時間建立待認領家事；同一週期家事尚未完成時，不重複堆積。', inline=False)
        card.set_footer(text=f'共 {len(self.rows)} 筆 · 第 {self.page + 1}/{max(1, (len(self.rows) + 4) // 5)} 頁 · 選取項目即可操作')
        return card

    async def interaction_check(self, i):
        if not await super().interaction_check(i):
            return False
        if self.manager_mode:
            try:
                await permitted(self.bot, i, admin=True)
            except LifeError as error:
                await send(i, str(error))
                return False
        return True

    async def details(self, i, row):
        if self.mode in ('tasks', 'tasks_done', 'mine'):
            current = next(t for t in store().list_tasks('ALL') if t['id'] == row['id'])
            return await send(i, embed=show.task_card(store(), current), view=TaskView(self.bot, current, self.actor))
        view = DetailView(self.bot, self.actor, self.mode, row, manager_mode=self.manager_mode)
        await send(i, embed=view.card(), view=view)


class DetailView(GuardedView):
    def __init__(self, bot: commands.Bot, actor, mode, row, *, manager_mode=False):
        super().__init__(bot, actor)
        self.manager_mode = manager_mode
        self.mode, self.row = mode, row
        if mode in ('stock', 'low'):
            item = row.get('item_name') or row.get('item')
            async def shopping(i: discord.Interaction):
                existing = next((t for t in store().list_tasks() if t['kind'] == 'shopping' and t['item'].casefold() == item.casefold()), None)
                if existing:
                    return await send(i, '這個品項已有未完成採買任務，可直接接手：', embed=show.task_card(store(), existing), view=TaskView(bot, existing, actor))
                qty = max(1, row.get('minimum', 1) - row.get('amount', 0))
                await i.response.send_modal(ActionForm(bot, actor, 'shopping', {'item': item, 'quantity': qty, 'unit': row.get('unit') or '個', 'place': row.get('place', '')}))
            self.action('建立採買草稿', shopping, style=discord.ButtonStyle.primary)
            async def threshold(i: discord.Interaction):
                await i.response.send_modal(ActionForm(bot, actor, 'threshold', {'item': item, 'minimum': row.get('minimum', 1), 'unit': row.get('unit') or '個'}))
            self.action('設定最低庫存', threshold)
            if mode == 'stock':
                async def stock(i: discord.Interaction):
                    await i.response.send_modal(ActionForm(bot, actor, 'stock', {'item_name': item, 'unit': row.get('unit') or '個'}))
                self.action('補貨／消耗', stock)
                async def delete(i: discord.Interaction):
                    await permitted(bot, i)
                    await i.response.defer(ephemeral=True)
                    d = await asyncio.to_thread(store().create_draft, str(i.user.id), 'stock_delete', {'item_name': item})
                    await send(i, embed=show.draft_card(store(), d), view=DraftView(bot, d))
                self.action('移除品項', delete, style=discord.ButtonStyle.danger)
        elif mode == 'foods':
            async def consume(i: discord.Interaction):
                await i.response.send_modal(ActionForm(bot, actor, 'consume', row))
            self.action('記錄消耗／丟棄', consume)
        elif mode == 'expenses':
            current = next(e for e in store().expenses() if e['id'] == row['id'])
            debtors = [u for u in current['shares'] if u != current['payer'] and u not in current['settled']]
            if current['payer'] == str(actor) and debtors and not current.get('voided'):
                selector = discord.ui.Select(placeholder='選擇已收到款項的成員', options=[
                    discord.SelectOption(label=show.name(store(), u).replace('\\', '')[:100], value=u) for u in debtors[:25]])
                async def settle(i: discord.Interaction):
                    await permitted(bot, i)
                    await i.response.defer(ephemeral=True)
                    d = await asyncio.to_thread(store().create_draft, str(i.user.id), 'settle', {'expense_id': row['id'], 'debtor_id': selector.values[0]})
                    await send(i, embed=show.draft_card(store(), d), view=DraftView(bot, d))
                selector.callback = settle
                self.add_item(selector)
            if current['payer'] == str(actor) and not current.get('voided') and not current['settled']:
                async def void(i: discord.Interaction):
                    await permitted(bot, i)
                    await i.response.defer(ephemeral=True)
                    draft = await asyncio.to_thread(store().create_draft, str(i.user.id), 'expense_void', {'expense_id': row['id']})
                    await send(i, embed=show.draft_card(store(), draft), view=DraftView(bot, draft))
                self.action('撤銷誤登支出', void, style=discord.ButtonStyle.danger)
        elif mode == 'templates':
            async def use(i: discord.Interaction):
                snapshot = store().product_snapshot()['templates'].get(row['id'])
                if not snapshot:
                    raise LifeError('範本已移除，請重新整理。')
                await i.response.send_modal(ActionForm(bot, actor, 'shopping' if snapshot['task']['kind'] == 'shopping' else 'chore', snapshot['task']))
            self.action('使用這個範本', use, style=discord.ButtonStyle.primary)
            if row['owner'] == str(actor) or self.manager_mode:
                async def remove(i: discord.Interaction):
                    await permitted(bot, i, admin=self.manager_mode)
                    await i.response.defer(ephemeral=True)
                    await asyncio.to_thread(store().delete_template, str(i.user.id), row['id'], self.manager_mode)
                    await send(i, '範本已移除，原本的任務與庫存不受影響。')
                self.action('移除此範本' if self.manager_mode else '移除我的範本', remove)
        elif mode == 'schedules':
            if row['owner'] == str(actor) or self.manager_mode:
                for label, action in [('恢復' if row['paused'] else '暫停', 'resume' if row['paused'] else 'pause'), ('移除排程', 'delete')]:
                    async def change(i: discord.Interaction, selected=action):
                        await permitted(bot, i, admin=self.manager_mode)
                        await i.response.defer(ephemeral=True)
                        await asyncio.to_thread(store().change_schedule, str(i.user.id), row['id'], selected, self.manager_mode)
                        await send(i, '排程已更新；已建立的任務會保留。')
                    self.action(label, change)

    async def interaction_check(self, i):
        if not await super().interaction_check(i):
            return False
        if self.manager_mode:
            try:
                await permitted(self.bot, i, admin=True)
            except LifeError as error:
                await send(i, str(error))
                return False
        return True

    def card(self):
        r = self.row
        if self.mode == 'expenses':
            return show.expense_card(store(), next(e for e in store().expenses() if e['id'] == r['id']))
        if self.mode in ('stock', 'low'):
            return show.embed(r.get('item_name') or r['item'], f"目前庫存：{r.get('amount', 0)} {r.get('unit', '')}" +
                              (f"\n最低庫存：{r['minimum']}" if 'minimum' in r else ''))
        if self.mode == 'foods':
            expired = parse_time(r['expires']) <= now()
            return show.embed(r['item'], f"{r['quantity']} {r['unit']}\n保存期限：{show.display_time(r['expires'])}" +
                              ('\n已過期，請確認後記錄丟棄。' if expired else ''))
        if self.mode == 'templates':
            return show.embed('常用範本 · ' + r['name'], '點選使用後可修改數量、地點或期限，再送出建立。')
        return show.embed('週期家事 · ' + r['title'], ('已暫停' if r['paused'] else '下次建立：' + show.display_time(r['next_run'])) + '\n時間採台灣時間。')


async def after_change(bot: commands.Bot, operation, result):
    tasks = result if operation == 'batch_tasks' else [result] if operation in ('create_task', 'task_action') else []
    for task in tasks:
        await publish_task(bot, task)
    await refresh_panels(bot)


async def publish_task(bot: commands.Bot, task):
    try:
        family = store().family_snapshot()
        channel_id = family['chat_channel_id']
        if not channel_id:
            return
        channel = bot.get_channel(int(channel_id)) or await bot.fetch_channel(int(channel_id))
        if not isinstance(channel, discord.TextChannel) or str(channel.guild.id) != family['guild_id']:
            return
        with store().state() as state:
            old = state.get('task_messages', {}).get(task['id'])
        if old and old['channel_id'] == str(channel.id):
            try:
                message = await channel.fetch_message(int(old['message_id']))
                await message.edit(embed=show.task_card(store(), task), view=TaskView(bot, task))
                return
            except discord.NotFound:
                pass
        message = await channel.send(embed=show.task_card(store(), task), view=TaskView(bot, task),
                                     allowed_mentions=discord.AllowedMentions.none())
        store().save_task_message(task['id'], channel.id, message.id)
    except Exception as error:
        Logger.warning(f'任務已儲存，共用卡片暫時無法更新：{type(error).__name__}')


async def refresh_panels(bot: commands.Bot):
    for saved in store().product_snapshot()['panels'].values():
        try:
            if saved['guild_id'] != str(manager().household_guild_id):
                continue
            channel = bot.get_channel(int(saved['channel_id'])) or await bot.fetch_channel(int(saved['channel_id']))
            if not isinstance(channel, discord.TextChannel) or str(channel.guild.id) != saved['guild_id']:
                continue
            message = await channel.fetch_message(int(saved['message_id']))
            await message.edit(embed=home_card(), view=HomeView(bot))
        except discord.HTTPException as error:
            Logger.info(f'生活面板暫時無法更新：{type(error).__name__}')


async def ensure_panel(bot: commands.Bot):
    family = store().family_snapshot()
    target = family['chat_channel_id']
    if not target:
        raise LifeError('請先從家庭設定選擇聊天頻道。')
    for saved in store().product_snapshot()['panels'].values():
        if saved['channel_id'] == target and saved['guild_id'] == family['guild_id']:
            try:
                channel = bot.get_channel(int(target)) or await bot.fetch_channel(int(target))
                message = await channel.fetch_message(int(saved['message_id']))
                await message.edit(embed=home_card(), view=HomeView(bot))
                return message
            except discord.NotFound:
                pass
    channel = bot.get_channel(int(target)) or await bot.fetch_channel(int(target))
    from src.family_access import check_channel
    await check_channel(bot, manager(), channel.guild, channel)
    message = await channel.send(embed=home_card(), view=HomeView(bot), allowed_mentions=discord.AllowedMentions.none())
    store().save_panel(family['guild_id'], channel.id, message.id)
    return message


def admin_cog(bot: commands.Bot):
    cog = bot.get_cog('FamilyAdminCog')
    if cog is None:
        raise LifeError('家庭管理模組尚未就緒，請稍後重試。')
    return cog


def settings_card():
    family = store().family_snapshot()
    card = show.embed('家庭設定', '管理者可在這裡選人、調整頻道與提醒。')
    members = [m for m in family['members'].values() if m['active']]
    card.add_field(name='家庭成員', value='、'.join(show.name(store(), m['id']) for m in members)[:1024] or '尚未登記', inline=False)
    reminders = family['reminders']
    card.add_field(name='提醒', value='開啟' if reminders['enabled'] else '關閉', inline=True)
    card.add_field(name='安靜時段（台灣時間）', value=(reminders['quiet_start'] + '–' + reminders['quiet_end']) if reminders['quiet_start'] else '未設定', inline=True)
    return card


class AdminView(GuardedView):
    async def interaction_check(self, i: discord.Interaction):
        try:
            await permitted(self.bot, i, admin=True)
            if self.actor and self.actor != str(i.user.id):
                raise LifeError('請開啟自己的家庭管理畫面。')
            return True
        except LifeError as error:
            await send(i, str(error))
            return False


class SetupView(AdminView):
    def __init__(self, bot, actor):
        super().__init__(bot, actor)
        async def setup(i):
            await i.response.send_modal(FamilyForm(bot, actor, 'setup'))
        self.action('開始設定家庭', setup, style=discord.ButtonStyle.primary)


class SettingsView(AdminView):
    def __init__(self, bot, actor):
        super().__init__(bot, actor)
        for label, kind in [('新增成員', 'add'), ('聊天頻道', 'channel'), ('提醒設定', 'reminders')]:
            async def form(i, selected=kind):
                await i.response.send_modal(FamilyForm(bot, i.user.id, selected))
            self.action(label, form, row=0)
        async def members(i):
            await send(i, '選擇要修改稱呼或移除的家庭成員：', view=MemberSelectView(bot, i.user.id))
        self.action('管理成員', members, row=0)
        for label, method in [('狀態檢查', 'status'), ('操作紀錄', 'history')]:
            async def command(i, selected=method):
                cog = admin_cog(bot)
                await getattr(cog, selected).callback(cog, i)
            self.action(label, command, row=1)
        async def panel(i):
            await permitted(bot, i, admin=True)
            await i.response.defer(ephemeral=True)
            message = await ensure_panel(bot)
            await send(i, '生活面板已建立／更新，可由管理者在頻道手動釘選。\n' + message.jump_url)
        self.action('建立／更新共用面板', panel, row=1, style=discord.ButtonStyle.primary)
        for label, mode in [('整理家庭範本', 'templates'), ('管理家庭排程', 'schedules')]:
            async def manage(i, selected=mode):
                await permitted(bot, i, admin=True)
                view = ListView(bot, i.user.id, selected, manager_mode=True)
                await send(i, embed=view.card(), view=view)
            self.action(label, manage, row=2)


class MemberSelectView(AdminView):
    def __init__(self, bot, actor):
        super().__init__(bot, actor)
        selector = discord.ui.UserSelect(placeholder='選取要管理的家庭成員', min_values=1, max_values=1)
        async def selected(i):
            member = selector.values[0]
            record = manager().get_member_data_by_id(member.id)
            if not record:
                raise LifeError('這個帳號尚未登記，可從「新增成員」加入。')
            view = AdminView(bot, actor)
            async def rename(j):
                await j.response.send_modal(FamilyForm(bot, j.user.id, 'rename', target=member))
            async def remove(j):
                cog = admin_cog(bot)
                await cog.remove.callback(cog, j, member)
            view.action('修改助理稱呼', rename)
            view.action('移除成員', remove, style=discord.ButtonStyle.danger)
            await send(i, embed=show.embed('家庭成員 · ' + (record.get('alias') or record.get('role') or member.display_name)), view=view)
        selector.callback = selected
        self.add_item(selector)


class FamilyForm(BaseForm):
    def __init__(self, bot, actor, kind, target=None):
        super().__init__(bot, actor, {'setup': '設定家庭', 'add': '新增家庭成員', 'rename': '修改助理稱呼',
                                     'channel': '選擇聊天頻道', 'reminders': '提醒設定'}[kind])
        self.kind, self.target = kind, target
        if kind == 'add':
            self.people = discord.ui.UserSelect(placeholder='選擇 Discord 帳號', min_values=1, max_values=1, required=True)
            self.add_item(discord.ui.Label(text='家庭成員', component=self.people))
            self.text('alias', '助理稱呼（不填則使用 Discord 顯示名稱）', required=False)
        elif kind == 'rename':
            self.text('alias', '助理稱呼', manager().get_member_data_by_id(target.id).get('alias', target.display_name))
        elif kind == 'setup':
            self.channel = discord.ui.ChannelSelect(channel_types=[discord.ChannelType.text], min_values=0, max_values=1, required=False)
            self.add_item(discord.ui.Label(text='聊天頻道（不選則使用目前頻道）', component=self.channel))
            self.text('alias', '助理對你的稱呼（選填）', required=False)
        elif kind == 'channel':
            self.channel = discord.ui.ChannelSelect(channel_types=[discord.ChannelType.text], min_values=1, max_values=1, required=True)
            self.add_item(discord.ui.Label(text='新的家庭聊天頻道', component=self.channel))
        elif kind == 'reminders':
            settings = store().family_snapshot()['reminders']
            self.choice('enabled', '是否開啟提醒', [('開啟', 'on'), ('關閉', 'off')], 'on' if settings['enabled'] else 'off')
            self.channel = discord.ui.ChannelSelect(channel_types=[discord.ChannelType.text], min_values=0, max_values=1, required=False)
            self.add_item(discord.ui.Label(text='提醒頻道（不選則沿用，首次使用聊天頻道）', component=self.channel))
            self.text('start', '安靜時段開始（選填，台灣時間）', settings['quiet_start'], required=False, hint='22:00；兩欄都清空可取消安靜時段')
            self.text('end', '安靜時段結束（選填，台灣時間）', settings['quiet_end'], required=False, hint='08:00')

    async def selected_channel(self, i: discord.Interaction):
        if not self.channel.values:
            return None
        channel = self.channel.values[0]
        return i.guild.get_channel(channel.id) or await i.guild.fetch_channel(channel.id)

    async def on_submit(self, i: discord.Interaction):
        try:
            await self.authorize(i, admin=True)
            cog = admin_cog(self.bot)
            if self.kind == 'setup':
                await cog.setup_family.callback(cog, i, await self.selected_channel(i), self.value('alias') or None)
                if manager().check_member(i.user):
                    try:
                        message = await ensure_panel(self.bot)
                        await send(i, '已準備好生活面板：' + message.jump_url)
                    except discord.HTTPException:
                        life_command_mention = r_manager().get_app_command_mention_by_name("life")
                        await send(i, f'設定已保存。可執行 {life_command_mention} 開啟私人面板，或稍後重試建立共用面板。')
            elif self.kind == 'add':
                if not self.people.values:
                    raise LifeError('請選擇要加入的成員。')
                user = self.people.values[0]
                await cog.add.callback(cog, i, user, self.value('alias') or user.display_name)
            elif self.kind == 'rename':
                user = i.guild.get_member(self.target.id) or await i.guild.fetch_member(self.target.id)
                await cog.rename.callback(cog, i, user, self.value('alias'))
            elif self.kind == 'channel':
                channel = await self.selected_channel(i)
                if channel is None:
                    raise LifeError('請選擇文字頻道。')
                await cog.change_channel.callback(cog, i, channel)
            else:
                family = store().family_snapshot()
                channel = await self.selected_channel(i)
                if channel is None and not family['reminders']['channel_id']:
                    channel_id = family['chat_channel_id']
                    channel = i.guild.get_channel(int(channel_id)) if channel_id else None
                await cog.reminders.callback(cog, i, self.value('enabled') == 'on', channel,
                                               self.value('start') or 'off', self.value('end') or 'off')
            await refresh_panels(self.bot)
        except Exception as error:
            await failure(i, error)


async def open_home(bot: commands.Bot, interaction: discord.Interaction):
    from src.family_access import manager_allowed
    if not manager().in_household(interaction.guild_id):
        raise LifeError('請在設定的家庭伺服器開啟生活面板。')
    if not manager().check_member(interaction.user):
        if await manager_allowed(bot, manager(), interaction):
            return await send(interaction, '先選擇聊天頻道並登記自己，就可以開始使用。', view=SetupView(bot, interaction.user.id))
        raise LifeError('請管理者從家庭設定新增你為家庭成員。')
    await send(interaction, embed=home_card(), view=HomeView(bot))


def register(bot: commands.Bot):
    if hasattr(bot, 'add_view'):
        bot.add_view(HomeView(bot))
        bot.add_dynamic_items(TaskButton, DraftButton)


class AIResultView(GuardedView):
    """Open an actor's model answer/drafts privately from a normal chat message."""
    message: discord.Message
    
    def __init__(self, bot: commands.Bot, actor: int, text: str, draft_ids: list):
        super().__init__(bot, actor)
        self.message = None
        async def open_result(i: discord.Interaction):
            await i.response.defer(ephemeral=True)
            if not draft_ids:
                return await send(i, text)
            for draft_id in draft_ids:
                try:
                    draft = store().get_draft(str(i.user.id), draft_id)
                    if draft['status'] == 'pending':
                        await send(i, embed=show.draft_card(store(), draft), view=DraftView(bot, draft))
                    elif draft['status'] == 'committed':
                        await send(i, f'這份草稿已確認套用，可從 {r_manager().get_app_command_mention_by_name("life")} 查看最新資料。')
                    else:
                        await send(i, '這份草稿已取消，沒有套用。')
                except LifeError as error:
                    await send(i, str(error))
        self.action('查看並確認草稿' if draft_ids else '查看我的回覆', open_result, style=discord.ButtonStyle.primary)

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(content=f'這個私人入口已逾時。可從 {r_manager().get_app_command_mention_by_name("life")} 的「待確認草稿」繼續，或重新詢問。', view=None)
            except discord.HTTPException:
                pass
