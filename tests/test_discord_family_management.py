"""Exercise real Discord cogs, selectors, permission gates and confirmation callbacks.
Only HTTP/service setup and Discord interaction delivery are replaced.
"""
import asyncio
from contextlib import contextmanager
import importlib
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from src.life_store import LifeError, LifeStore


def run(awaitable):
    return asyncio.run(awaitable)


def make_member(member_id, guild, *, manage=False):
    member = MagicMock(spec=discord.Member)
    member.id = member_id
    member.name = 'user' + str(member_id)
    member.display_name = 'Discord ' + str(member_id)
    member.bot = False
    member.guild = guild
    member.guild_permissions = discord.Permissions(manage_guild=manage)
    member.send = AsyncMock()
    return member


def make_channel(channel_id, guild, *, send=True):
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = channel_id
    channel.name = 'channel-' + str(channel_id)
    channel.guild = guild
    channel.permissions_for.return_value = discord.Permissions(
        view_channel=True, send_messages=send, read_message_history=True, embed_links=True,
    )
    channel.send = AsyncMock()
    return channel


def make_interaction(user, guild, channel, *, name='family'):
    response = SimpleNamespace(done=False)
    async def defer(**kwargs):
        response.done = True
    async def send_message(*args, **kwargs):
        response.done = True
    response.defer = AsyncMock(side_effect=defer)
    response.send_message = AsyncMock(side_effect=send_message)
    response.edit_message = AsyncMock()
    response.autocomplete = AsyncMock()
    response.is_done = lambda: response.done
    return SimpleNamespace(
        user=user, guild=guild, guild_id=guild.id if guild else None, channel=channel,
        extras={},
        response=response, data={'name': name}, type=discord.InteractionType.application_command,
        followup=SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(edit=AsyncMock()))),
        original_response=AsyncMock(return_value=SimpleNamespace(edit=AsyncMock())),
    )


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVELOPMENT_SERVER_ID', '100')
    monkeypatch.setenv('LIFE_DB_PATH', str(tmp_path / 'initial.sqlite3'))
    # Avoid credentials/network access while importing the real application.
    from src.core.managers.spread_manager import SpreadManager
    def offline_spread(self):
        self.client = None
        self.spreads = {}
    monkeypatch.setattr(SpreadManager, '__init__', offline_spread)
    from src.core.services import family_manager
    store = LifeStore(tmp_path / 'family.sqlite3')
    store.initialize_family(100, [
        {'id': 1, 'name': 'one', 'role': 'One', 'display_name': 'Discord 1'},
        {'id': 2, 'name': 'two', 'role': 'Two', 'display_name': 'Discord 2'},
    ], 200)
    monkeypatch.setattr(family_manager, 'life_store', store)
    monkeypatch.setattr(family_manager, 'household_guild_id', 100)
    monkeypatch.setattr(family_manager, 'management_lock', asyncio.Lock())
    family_manager.refresh_family_settings()
    guild = SimpleNamespace(id=100, me=object())
    actor = make_member(1, guild, manage=True)
    channel = make_channel(200, guild)
    bot = SimpleNamespace(
        is_owner=AsyncMock(return_value=False), get_channel=lambda cid: channel,
        fetch_channel=AsyncMock(return_value=channel), user=SimpleNamespace(id=999),
        sync_app_commands=AsyncMock(return_value=True),
        command_sync=SimpleNamespace(inspect_remote=AsyncMock(return_value=True)),
    )
    monkeypatch.setattr(family_manager, 'bot', bot)
    admin = importlib.import_module('src.cogs.family_admin')
    cog = admin.FamilyAdminCog(bot)
    return SimpleNamespace(store=store, manager=family_manager, guild=guild, actor=actor,
                           channel=channel, bot=bot, cog=cog, admin=admin,
                           interaction=make_interaction(actor, guild, channel))


def test_user_selector_and_group_schema_are_real_discord_commands(app):
    parameters = {parameter.name: parameter for parameter in app.cog.add.parameters}
    assert parameters['member'].type is discord.AppCommandOptionType.user
    group = app.cog.__cog_app_commands_group__
    assert {command.name for command in group.commands} == {
        'setup', 'add', 'rename', 'remove', 'channel', 'reminders', 'guide', 'status', 'history',
    }


def test_add_succeeds_when_dm_is_closed_and_alias_does_not_edit_discord(app):
    async def exercise():
        member = make_member(4, app.guild)
        member.send.side_effect = discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'DM blocked')
        await app.cog.add.callback(app.cog, app.interaction, member, '小明')
        assert app.manager.check_member(member)
        assert app.manager.get_member_data_by_id(4)['alias'] == '小明'
        assert app.manager.get_role_display_name_map()['小明']['name'] == '小明'
        member.edit.assert_not_called()
        member.add_roles.assert_not_called()
        assert LifeStore(app.store.path).family_snapshot()['members']['4']['active']
    run(exercise())


def test_failed_commit_never_grants_membership_or_sends_dm(app, monkeypatch):
    original_state = app.store.state
    @contextmanager
    def fail_commit(write=False):
        with original_state(write) as state:
            yield state
            if write:
                raise sqlite3.OperationalError('disk full')
    monkeypatch.setattr(app.store, 'state', fail_commit)
    member = make_member(4, app.guild)
    with pytest.raises(sqlite3.OperationalError):
        run(app.cog.add.callback(app.cog, app.interaction, member, 'Four'))
    assert 4 not in app.manager.family_member_ids
    assert not app.manager.check_member(member)
    member.send.assert_not_awaited()


@pytest.mark.parametrize('method,args', [
    ('setup_family', ()), ('add', (None, 'Alias')), ('rename', (None, 'Alias')),
    ('remove', (None,)), ('change_channel', (None,)), ('reminders', ()),
    ('status', ()), ('history', ()),
])
def test_every_admin_command_checks_runtime_permissions(app, method, args):
    app.actor.guild_permissions.manage_guild = False
    before = app.store.family_snapshot()
    command = getattr(app.cog, method)
    with pytest.raises(LifeError):
        run(command.callback(app.cog, app.interaction, *args))
    assert app.store.family_snapshot() == before


def test_bot_owner_can_manage_but_cannot_cross_households(app):
    app.actor.guild_permissions.manage_guild = False
    app.bot.is_owner.return_value = True
    run(app.cog.begin(app.interaction))
    app.interaction.guild_id = 777
    with pytest.raises(LifeError):
        run(app.cog.begin(app.interaction))


def test_setup_repeated_is_idempotent_through_discord(app):
    async def exercise():
        for _ in range(2):
            interaction = make_interaction(app.actor, app.guild, app.channel)
            await app.cog.setup_family.callback(app.cog, interaction)
    before = app.store.family_snapshot()
    run(exercise())
    assert app.store.family_snapshot() == before


def test_confirmation_rejects_other_actor_and_revoked_permission(app):
    async def exercise():
        target = make_member(2, app.guild)
        await app.cog.remove.callback(app.cog, app.interaction, target)
        view = app.interaction.followup.send.call_args.kwargs['view']
        assert app.manager.check_member(target)
        impostor = make_interaction(make_member(3, app.guild, manage=True), app.guild, app.channel)
        await view.confirm.callback(impostor)
        assert app.manager.check_member(target)
        app.actor.guild_permissions.manage_guild = False
        revoked = make_interaction(app.actor, app.guild, app.channel)
        await view.confirm.callback(revoked)
        assert app.manager.check_member(target)
    run(exercise())


def test_confirmation_failure_is_retryable_and_does_not_remove(app, monkeypatch):
    async def exercise():
        member = make_member(2, app.guild)
        await app.cog.remove.callback(app.cog, app.interaction, member)
        view = app.interaction.followup.send.call_args.kwargs['view']
        commit = app.manager.commit_family_change
        monkeypatch.setattr(app.manager, 'commit_family_change', AsyncMock(side_effect=OSError('disk full')))
        await view.confirm.callback(make_interaction(app.actor, app.guild, app.channel))
        assert app.manager.check_member(member)
        assert not view.is_finished()
        monkeypatch.setattr(app.manager, 'commit_family_change', commit)
        await view.confirm.callback(make_interaction(app.actor, app.guild, app.channel))
        assert not app.manager.check_member(member)
        assert view.is_finished()
    run(exercise())


def test_removal_rechecks_new_claim_at_confirmation(app):
    async def exercise():
        member = make_member(2, app.guild)
        await app.cog.remove.callback(app.cog, app.interaction, member)
        view = app.interaction.followup.send.call_args.kwargs['view']
        task = app.store.create_task('1', 'later task')
        app.store.transition('2', task['id'], 'claim')
        await view.confirm.callback(make_interaction(app.actor, app.guild, app.channel))
        assert app.manager.check_member(member)
    run(exercise())


def test_channel_change_requires_confirmation_and_updates_immediately(app):
    async def exercise():
        channel = make_channel(201, app.guild)
        await app.cog.change_channel.callback(app.cog, app.interaction, channel)
        view = app.interaction.followup.send.call_args.kwargs['view']
        assert app.manager.agent_channel_id_map == {100: 200}
        await view.confirm.callback(make_interaction(app.actor, app.guild, app.channel))
        assert app.manager.agent_channel_id_map == {100: 201}
        assert app.store.family_snapshot()['chat_channel_id'] == '201'
    run(exercise())


def test_channel_permissions_rechecked_before_commit(app):
    async def exercise():
        channel = make_channel(201, app.guild)
        await app.cog.change_channel.callback(app.cog, app.interaction, channel)
        view = app.interaction.followup.send.call_args.kwargs['view']
        channel.permissions_for.return_value.send_messages = False
        await view.confirm.callback(make_interaction(app.actor, app.guild, app.channel))
        assert app.manager.agent_channel_id_map == {100: 200}
    run(exercise())


def test_cancel_channel_change_and_timeout_do_not_write(app):
    async def exercise():
        await app.cog.change_channel.callback(app.cog, app.interaction, make_channel(201, app.guild))
        view = app.interaction.followup.send.call_args.kwargs['view']
        await view.cancel.callback(make_interaction(app.actor, app.guild, app.channel))
        assert app.manager.agent_channel_id_map == {100: 200}
        await view.on_timeout()
        assert app.manager.agent_channel_id_map == {100: 200}
    run(exercise())


def test_guide_status_and_history_are_reachable(app):
    async def exercise():
        for method in ('guide', 'status', 'history'):
            interaction = make_interaction(app.actor, app.guild, app.channel)
            command = getattr(app.cog, method)
            await command.callback(app.cog, interaction)
            sent = interaction.followup.send if interaction.response.done and interaction.followup.send.called else interaction.response.send_message
            assert sent.called
    run(exercise())


def test_real_tree_blocks_other_guild_and_removed_member_autocomplete(app):
    async def exercise():
        from discord.ext import commands
        from src.family_access import HouseholdCommandTree
        bot = commands.Bot(command_prefix='!', intents=discord.Intents.none(), tree_cls=HouseholdCommandTree)
        async with bot:
            outsider = make_interaction(app.actor, SimpleNamespace(id=777), app.channel, name='life_dashboard')
            assert not await bot.tree.interaction_check(outsider)
            app.store.remove_family_member(100, '1', '2')
            removed = make_interaction(make_member(2, app.guild), app.guild, app.channel, name='add_grocery')
            removed.type = discord.InteractionType.autocomplete
            assert not await bot.tree.interaction_check(removed)
            removed.response.autocomplete.assert_awaited_once_with([])
            assert await bot.tree.interaction_check(app.interaction)
    run(exercise())


def test_reminder_delivery_respects_channel_scope_and_marks_only_sent(app, monkeypatch):
    async def exercise():
        module = importlib.import_module('src.cogs.life')
        monkeypatch.setattr(module, 'store', app.store)
        app.store.threshold('milk', 2)
        app.store.configure_reminders(100, '1', {'enabled': True, 'channel_id': '201'})
        cog = object.__new__(module.LifeCog)
        cog.bot = app.bot
        foreign = make_channel(201, SimpleNamespace(id=777, me=object()))
        app.bot.get_channel = lambda channel_id: foreign
        await module.LifeCog.reminder_loop.coro(cog)
        foreign.send.assert_not_awaited()
        assert app.store.reminders()
        target = make_channel(201, app.guild)
        app.bot.get_channel = lambda channel_id: target
        target.send.side_effect = RuntimeError('network')
        await module.LifeCog.reminder_loop.coro(cog)
        assert app.store.reminders()
        target.send.side_effect = None
        await module.LifeCog.reminder_loop.coro(cog)
        assert not app.store.reminders()
    run(exercise())


def test_all_cogs_load_before_automatic_sync(app, monkeypatch):
    async def exercise():
        from src.core.bot_engine import BotEngine
        bot = BotEngine(discord.Intents.none())
        monkeypatch.setattr(bot, 'setup_services', AsyncMock())
        monkeypatch.setattr(bot, 'passes_bot', AsyncMock())
        async def sync():
            assert len(bot.extensions) == len(bot.initial_extensions)
            assert bot.get_cog('FamilyAdminCog') is not None
            return bot.tree.get_commands()
        monkeypatch.setattr(bot.tree, 'sync', AsyncMock(side_effect=sync))
        async with bot:
            await bot.setup_hook()
            from src.command_sync import command_paths
            paths = command_paths(bot.tree.get_commands())
            assert 'family setup' in paths and 'life_dashboard' in paths
            for command in bot.tree.get_commands():
                command.to_dict(bot.tree)
            assert bot.command_sync.synced
    run(exercise())


def test_failed_cog_loading_does_not_publish_partial_commands(app, monkeypatch):
    async def exercise():
        from src.core.bot_engine import BotEngine
        bot = BotEngine(discord.Intents.none())
        bot.initial_extensions = ['good', 'bad']
        monkeypatch.setattr(bot, 'setup_services', AsyncMock())
        monkeypatch.setattr(bot, 'passes_bot', AsyncMock())
        monkeypatch.setattr(bot, 'load_extension', AsyncMock(side_effect=[None, RuntimeError('bad module')]))
        monkeypatch.setattr(bot.tree, 'sync', AsyncMock())
        async with bot:
            with pytest.raises(RuntimeError):
                await bot.setup_hook()
            bot.tree.sync.assert_not_awaited()
            assert not bot.command_sync.ready
    run(exercise())


def test_natural_language_tools_respect_alias_and_revoked_access(app):
    from src.agent.agent_toolbox import Toolbox
    box = Toolbox(tools=[])
    app.store.rename_family_member(100, '1', '2', '小明')
    app.manager.refresh_family_settings()
    ok, result = box.process_tool('life_members', '{}', prefills={'user_id': '2', 'user_name': '小明'})
    assert ok and '小明' in result
    app.store.remove_family_member(100, '1', '2')
    app.manager.refresh_family_settings()
    ok, result = box.process_tool('read_all_groceries', '{}', prefills={'user_id': '2', 'user_name': '小明'})
    assert not ok


def test_reminders_configuration_and_channel_replacement_confirmation(app):
    async def exercise():
        target = make_channel(201, app.guild)
        app.bot.get_channel = lambda channel_id: target
        await app.cog.reminders.callback(app.cog, app.interaction, True, target, '22:00', '08:00')
        assert app.store.family_snapshot()['reminders']['channel_id'] == '201'
        replacement = make_channel(202, app.guild)
        second = make_interaction(app.actor, app.guild, app.channel)
        app.bot.get_channel = lambda channel_id: replacement
        await app.cog.reminders.callback(app.cog, second, channel=replacement)
        view = second.followup.send.call_args.kwargs['view']
        assert app.store.family_snapshot()['reminders']['channel_id'] == '201'
        await view.confirm.callback(make_interaction(app.actor, app.guild, app.channel))
        assert app.store.family_snapshot()['reminders']['channel_id'] == '202'
    run(exercise())


def test_dashboard_callback_uses_real_data_and_requires_membership(app, monkeypatch):
    async def exercise():
        module = importlib.import_module('src.cogs.life')
        monkeypatch.setattr(module, 'store', app.store)
        cog = object.__new__(module.LifeCog)
        cog.bot = app.bot
        app.store.create_task('1', '倒垃圾')
        await module.LifeCog.dashboard.callback(cog, app.interaction)
        embed = app.interaction.followup.send.call_args.kwargs['embed']
        assert '倒垃圾' in embed.fields[0].value
        outsider = make_interaction(make_member(9, app.guild), app.guild, app.channel)
        await module.LifeCog.dashboard.callback(cog, outsider)
        assert 'embed' not in outsider.followup.send.call_args.kwargs
    run(exercise())


def test_legacy_sheets_import_once_then_removed_members_stay_removed(app, monkeypatch):
    async def exercise():
        from src.core.managers.family_manager import FamilyManager
        store = LifeStore(app.store.path.parent / 'upgrade.sqlite3')
        monkeypatch.setenv('LIFE_DB_PATH', str(store.path))
        manager = FamilyManager(SimpleNamespace())
        async def channels():
            manager.agent_channel_id_map = {100: 200, 777: 888}
        async def members():
            manager.family_member_datas = [{'id': 1, 'name': 'one', 'role': 'One'}]
        manager.load_in_all_agent_channel_from_spread = AsyncMock(side_effect=channels)
        manager.load_in_all_member_from_spread = AsyncMock(side_effect=members)
        manager.load_in_all_grocery_from_spread = AsyncMock()
        manager.load_in_all_notes_from_spread = AsyncMock()
        await manager.setup()
        assert manager.agent_channel_id_map == {100: 200}
        manager.life_store.remove_family_member(100, '1', '1')
        await manager.setup()
        manager.load_in_all_member_from_spread.assert_awaited_once()
        assert manager.family_member_ids == []
    run(exercise())


def test_tool_module_failure_aborts_startup(app, monkeypatch):
    from src.agent.agent_toolbox import Toolbox
    monkeypatch.setattr(Toolbox, 'load_extension', MagicMock(side_effect=RuntimeError('tool load failed')))
    with pytest.raises(RuntimeError):
        Toolbox(tools=[])


def test_real_main_tree_serializes_all_35_operations(app, monkeypatch):
    async def exercise():
        from src.core.bot_service import BotService
        from src.command_sync import command_paths
        monkeypatch.setattr(BotService, 'setup_services', AsyncMock())
        monkeypatch.setattr(BotService, 'passes_bot', AsyncMock())
        async def sync():
            return BotService.tree.get_commands()
        monkeypatch.setattr(BotService.tree, 'sync', AsyncMock(side_effect=sync))
        async with BotService:
            await BotService.setup_hook()
            roots = BotService.tree.get_commands()
            paths = command_paths(roots)
            assert len(roots) == 27
            assert len(paths) == 35
            assert 'life' in paths
            for name in ('family setup', 'family add', 'family rename', 'family remove',
                         'family channel', 'family reminders', 'family guide', 'family status',
                         'family history', 'life_dashboard', 'add_grocery', 'life_task', 'life_expense'):
                assert name in paths
            for command in roots:
                command.to_dict(BotService.tree)
    run(exercise())


def test_family_error_is_handled_once(app):
    from discord import app_commands
    async def exercise():
        error = app_commands.CommandInvokeError(app.cog.add, LifeError('expected failure'))
        await app.cog.cog_app_command_error(app.interaction, error)
        from src.core.bot_service import on_app_command_error
        await on_app_command_error(app.interaction, error)
        assert app.interaction.response.send_message.await_count == 1
        app.interaction.followup.send.assert_not_awaited()
    run(exercise())


def test_internal_add_member_still_accepts_a_discord_user(app):
    async def exercise():
        resolved = make_member(4, app.guild)
        app.guild.get_member = lambda member_id: resolved
        user = MagicMock(spec=discord.User)
        user.id = 4
        user.bot = False
        saved = await app.manager.add_member(app.interaction, user, 'Four', app.actor)
        assert saved['alias'] == 'Four'
        assert app.manager.get_role_member('Four') is resolved
    run(exercise())

