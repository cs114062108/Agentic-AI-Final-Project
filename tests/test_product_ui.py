"""Exercise actual Discord components/callbacks; only network delivery is replaced."""
import asyncio
import importlib
import itertools
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from test_discord_family_management import app, make_interaction, make_member


def run(awaitable):
    return asyncio.run(awaitable)


@pytest.fixture
def ui(app, monkeypatch):
    module = importlib.import_module('src.life_ui')
    app.store.ensure_product()
    monkeypatch.setattr(module, 'after_change', AsyncMock())
    app.bot.get_cog = lambda name: app.cog if name == 'FamilyAdminCog' else None
    app.guild.get_channel = lambda channel_id: app.channel if channel_id == app.channel.id else None
    app.guild.fetch_channel = AsyncMock(return_value=app.channel)
    sequence = itertools.count(1000)
    def interaction(user=None, guild=None):
        i = make_interaction(user or app.actor, guild or app.guild, app.channel)
        i.client, i.id = app.bot, next(sequence)
        i.response.send_modal = AsyncMock()
        i.message = SimpleNamespace(edit=AsyncMock())
        i.edit_original_response = AsyncMock()
        return i
    app.ui, app.interaction_for = module, interaction
    return app


def set_values(form, **values):
    for key, value in values.items():
        form.fields[key]._value = str(value)


def test_native_forms_serialize_labels_and_selectors(ui):
    async def exercise():
        forms = [ui.ui.ActionForm(ui.bot, 1, kind) for kind in ('chore', 'shopping', 'batch', 'stock', 'food', 'threshold')]
        forms += [ui.ui.ExpenseForm(ui.bot, 1), ui.ui.ScheduleForm(ui.bot, 1)]
        forms += [ui.ui.FamilyForm(ui.bot, 1, kind) for kind in ('setup', 'add', 'channel', 'reminders')]
        for form in forms:
            components = form.to_components()
            assert 1 <= len(components) <= 5
            assert all(c['type'] == 18 for c in components)
        expense = ui.ui.ExpenseForm(ui.bot, 1)
        assert expense.people.type == discord.ComponentType.user_select
        home = ui.ui.HomeView(ui.bot)
        assert home.is_persistent()
        assert len(home.to_components()) <= 5
        assert all(len(row['components']) <= 5 for row in home.to_components())
    run(exercise())


def test_shopping_form_repeat_submit_and_dynamic_completion(ui):
    async def exercise():
        form = ui.ui.ActionForm(ui.bot, 1, 'shopping')
        set_values(form, item='雞蛋', quantity=2, unit='盒', due='', place='全聯')
        await form.on_submit(ui.interaction_for())
        await form.on_submit(ui.interaction_for())
        rows = ui.store.list_tasks()
        assert len(rows) == 1 and rows[0]['quantity'] == 2
        assert not ui.store.inventory()[0]
        t = rows[0]
        cls = ui.ui.TaskButton
        match = cls.__discord_ui_compiled_template__.fullmatch(f"lt:v1:task:{t['id']}:claim")
        item = await cls.from_custom_id(ui.interaction_for(), discord.ui.Button(), match)
        await item.callback(ui.interaction_for())
        assert ui.store.list_tasks()[0]['status'] == 'CLAIMED'
        await cls(t['id'], 'complete').callback(ui.interaction_for())
        await cls(t['id'], 'complete').callback(ui.interaction_for())
        assert ui.store.inventory()[0]['雞蛋']['amount'] == 2
        assert not ui.store.list_tasks()
    run(exercise())


def test_expense_native_selector_confirmation_and_settlement(ui):
    async def exercise():
        form = ui.ui.ExpenseForm(ui.bot, 1)
        set_values(form, title='雞蛋', amount='100')
        second = make_member(2, ui.guild)
        form.people._values = [ui.actor, second]
        i = ui.interaction_for()
        await form.on_submit(i)
        assert not ui.store.expenses()
        view = i.followup.send.call_args.kwargs['view']
        await view.children[0].callback(ui.interaction_for(second))
        assert not ui.store.expenses()
        await view.children[0].callback(ui.interaction_for())
        await view.children[0].callback(ui.interaction_for())
        expense = ui.store.expenses()[0]
        assert ui.store.dashboard(1)['receivable'] == 5000
        assert len(ui.store.expenses()) == 1
        detail = ui.ui.DetailView(ui.bot, 1, 'expenses', expense)
        selector = next(c for c in detail.children if isinstance(c, discord.ui.Select))
        selector._values = ['2']
        receipt = ui.interaction_for()
        await selector.callback(receipt)
        confirmation = receipt.followup.send.call_args.kwargs['view']
        await confirmation.children[0].callback(ui.interaction_for())
        assert ui.store.dashboard(1)['receivable'] == 0
    run(exercise())


def test_expense_unknown_member_is_explained_without_writing(ui):
    async def exercise():
        form = ui.ui.ExpenseForm(ui.bot, 1)
        set_values(form, title='test', amount=100)
        form.people._values = [ui.actor, make_member(9, ui.guild)]
        i = ui.interaction_for()
        await form.on_submit(i)
        assert not ui.store.expenses()
        assert '有效名冊' in i.followup.send.call_args.args[0]
    run(exercise())


def test_foreign_guild_or_removed_member_cannot_use_persistent_button(ui):
    async def exercise():
        task = ui.store.create_task('1', '掃地')
        foreign = SimpleNamespace(id=999, me=object())
        await ui.ui.TaskButton(task['id'], 'claim').callback(ui.interaction_for(guild=foreign))
        assert ui.store.list_tasks()[0]['status'] == 'OPEN'
        second = make_member(2, ui.guild)
        ui.store.remove_family_member(100, '1', '2')
        ui.manager.refresh_family_settings()
        await ui.ui.TaskButton(task['id'], 'claim').callback(ui.interaction_for(second))
        assert ui.store.list_tasks()[0]['status'] == 'OPEN'
    run(exercise())


def test_batch_preview_and_cancel_do_not_create_tasks(ui):
    async def exercise():
        form = ui.ui.ActionForm(ui.bot, 1, 'batch')
        set_values(form, items='雞蛋2盒、牛奶1瓶')
        i = ui.interaction_for()
        await form.on_submit(i)
        assert not ui.store.list_tasks()
        view = i.followup.send.call_args.kwargs['view']
        cancel = next(c for c in view.children if c.action_name == 'cancel')
        await cancel.callback(ui.interaction_for())
        assert not ui.store.list_tasks()
    run(exercise())


def test_schedule_form_creates_one_job_when_resubmitted(ui):
    async def exercise():
        form = ui.ui.ScheduleForm(ui.bot, 1)
        set_values(form, title='倒垃圾', clock='18:00', place='')
        await form.on_submit(ui.interaction_for())
        await form.on_submit(ui.interaction_for())
        assert len(ui.store.product_snapshot()['schedules']) == 1
    run(exercise())


def test_low_stock_draft_prefills_deficit_and_avoids_existing_task(ui):
    async def exercise():
        ui.store.adjust_stock('雞蛋', 2, '盒', '1')
        ui.store.threshold('雞蛋', 5, '全聯', '盒')
        row = ui.store.dashboard('1')['low_stock'][0]
        view = ui.ui.DetailView(ui.bot, 1, 'low', row)
        i = ui.interaction_for()
        await view.children[0].callback(i)
        form = i.response.send_modal.call_args.args[0]
        assert form.fields['quantity'].default == '3'
        ui.store.create_task('1', '雞蛋', kind='shopping', item='雞蛋')
        i = ui.interaction_for()
        await view.children[0].callback(i)
        i.response.send_modal.assert_not_awaited()
        assert len(ui.store.list_tasks()) == 1
    run(exercise())


def test_private_lists_paginate_and_formats_are_human_readable(ui):
    async def exercise():
        for n in range(12):
            ui.store.create_task('1', f'測試家事 {n}')
        view = ui.ui.ListView(ui.bot, 1, 'tasks', page=1)
        selector = next(c for c in view.children if isinstance(c, discord.ui.Select))
        assert len(selector.options) == 5
        assert '第 2/3 頁' in view.card().footer.text
        outsider = make_member(2, ui.guild)
        assert not await view.interaction_check(ui.interaction_for(outsider))
        assert '"status"' not in view.card().description
    run(exercise())


def test_member_settings_require_manage_server_and_support_initial_setup(ui):
    async def exercise():
        view = ui.ui.SettingsView(ui.bot, 1)
        ui.actor.guild_permissions.manage_guild = False
        i = ui.interaction_for()
        await view.children[0].callback(i)
        i.response.send_modal.assert_not_awaited()
        new_admin = make_member(3, ui.guild, manage=True)
        i = ui.interaction_for(new_admin)
        await ui.ui.open_home(ui.bot, i)
        assert isinstance(i.response.send_message.call_args.kwargs['view'], ui.ui.SetupView)
    run(exercise())


def test_member_home_renders_and_counts_shared_low_stock(ui):
    async def exercise():
        ui.store.threshold('雞蛋', 3, unit='盒')
        ui.store.create_task('1', '倒垃圾')
        i = ui.interaction_for()
        await ui.ui.open_home(ui.bot, i)
        card = i.response.send_message.call_args.kwargs['embed']
        assert '待認領 1 件' in card.fields[0].value
        assert '1 個品項' in card.fields[1].value
    run(exercise())


def test_void_button_only_changes_ledger_after_confirmation(ui):
    async def exercise():
        e = ui.store.expense('1', '誤登', 100, ['1', '2'])
        view = ui.ui.DetailView(ui.bot, 1, 'expenses', e)
        button = next(b for b in view.children if getattr(b, 'label', None) == '撤銷誤登支出')
        i = ui.interaction_for()
        await button.callback(i)
        assert not ui.store.expenses()[0].get('voided')
        draftview = i.followup.send.call_args.kwargs['view']
        await draftview.children[0].callback(ui.interaction_for())
        assert ui.store.expenses()[0]['voided']
        assert ui.store.dashboard('2')['payable'] == 0
    run(exercise())


def test_legacy_grocery_list_uses_native_inventory_view(ui):
    async def exercise():
        m = importlib.import_module('src.cogs.family')
        cog = object.__new__(m.FamilyCog)
        cog.bot = ui.bot
        ui.store.adjust_stock('雞蛋', 2, '盒', '1')
        i = ui.interaction_for()
        await m.FamilyCog.check_groceries.callback(cog, i)
        args = i.followup.send.call_args.kwargs
        assert isinstance(args['view'], ui.ui.ListView)
        assert '雞蛋' in args['embed'].description
        assert 'json' not in args['embed'].description
    run(exercise())


def test_manager_can_pause_others_schedule_but_lost_permission_is_rechecked(ui):
    async def exercise():
        job = ui.store.create_schedule('2', '倒垃圾', 'daily', '18:00')
        view = ui.ui.DetailView(ui.bot, 1, 'schedules', job, manager_mode=True)
        button = next(b for b in view.children if getattr(b, 'label', None) == '暫停')
        ui.actor.guild_permissions.manage_guild = False
        await button.callback(ui.interaction_for())
        assert not ui.store.product_snapshot()['schedules'][job['id']]['paused']
        ui.actor.guild_permissions.manage_guild = True
        await button.callback(ui.interaction_for())
        assert ui.store.product_snapshot()['schedules'][job['id']]['paused']
    run(exercise())


def test_ai_followup_with_financial_context_never_posts_answer_publicly(ui, monkeypatch):
    from contextlib import asynccontextmanager
    async def exercise():
        module = importlib.import_module('src.cogs.AI')
        fake = SimpleNamespace(chat_engage=AsyncMock(return_value='SkyTree應付你NT$50.00'),
                               take_pending_drafts=lambda _: [], model_name='offline')
        monkeypatch.setattr(module, 'AgentService', fake)
        ui.bot.user.mention = '<@999>'
        cog = object.__new__(module.AICog)
        cog.bot, cog._life_chat_locks = ui.bot, {}
        @asynccontextmanager
        async def typing():
            yield
        message = SimpleNamespace(author=ui.actor, content='<@999> 再說一次剛剛的內容',
            guild=ui.guild, channel=SimpleNamespace(typing=typing), reply=AsyncMock())
        await cog.call_chat(message)
        public = message.reply.call_args
        assert '50' not in public.args[0] and 'SkyTree' not in public.args[0]
        view = public.kwargs['view']
        assert isinstance(view, ui.ui.AIResultView)
        i = ui.interaction_for()
        await view.children[0].callback(i)
        assert 'NT$50.00' in i.followup.send.call_args.args[0]
    run(exercise())


def test_large_shopping_and_expense_previews_show_all_rows_within_discord_limits(ui):
    from src import life_present as show
    items = [{'title': '採買'+str(n), 'kind': 'shopping', 'item': f'品項{n}'+'x'*80,
              'quantity': n+1, 'unit': '盒'} for n in range(20)]
    draft = ui.store.create_draft('1', 'batch_tasks', {'items': items})
    card = show.draft_card(ui.store, draft)
    assert items[-1]['item'] in '\n'.join(f.value for f in card.fields)
    assert all(len(f.value) <= 1024 for f in card.fields) and len(card) <= 6000
    for n in range(3,26):
        ui.store.add_family_member(100, '1', {'id': n, 'name': str(n), 'display_name': str(n), 'alias': f'成員{n}'+'x'*70})
    bill = ui.store.expense('1', '全家分攤', 250, [str(n) for n in range(1,26)])
    card = show.expense_card(ui.store, bill)
    assert '成員25' in '\n'.join(f.value for f in card.fields)
    assert all(len(f.value) <= 1024 for f in card.fields) and len(card) <= 6000
