import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.command_sync import CommandSynchronizer, command_paths


def test_nested_command_paths_match_discord_response():
    local = SimpleNamespace(name='family', commands=[SimpleNamespace(name='setup', commands=[])])
    remote = SimpleNamespace(name='family', options=[SimpleNamespace(name='setup', type=1, options=[])])
    assert command_paths([local]) == command_paths([remote]) == {'family setup'}


def test_sync_requires_all_modules_then_failure_can_retry():
    async def exercise():
        commands = [SimpleNamespace(name='family', commands=[SimpleNamespace(name='setup', commands=[])])]
        tree = SimpleNamespace(sync=AsyncMock(side_effect=[RuntimeError('offline'), commands]), get_commands=lambda: commands)
        sync = CommandSynchronizer(tree)
        assert await sync.sync() is None
        tree.sync.assert_not_awaited()
        sync.ready = True
        with pytest.raises(RuntimeError):
            await sync.sync()
        assert not sync.syncing and not sync.synced
        await sync.sync()
        assert sync.synced and not sync.syncing and sync.last_error == ''
        assert sync.last_success
    asyncio.run(exercise())


def test_concurrent_syncs_do_not_double_register_and_manual_retry_is_possible():
    async def exercise():
        commands = [SimpleNamespace(name='life_dashboard', commands=[])]
        tree = SimpleNamespace(sync=AsyncMock(return_value=commands), get_commands=lambda: commands)
        sync = CommandSynchronizer(tree)
        sync.ready = True
        await asyncio.gather(sync.sync(), sync.sync())
        assert tree.sync.await_count == 1
        await sync.sync(force=True)
        assert tree.sync.await_count == 2
    asyncio.run(exercise())


def test_partial_remote_tree_is_not_reported_as_success():
    async def exercise():
        commands = [SimpleNamespace(name='life_dashboard', commands=[])]
        tree = SimpleNamespace(sync=AsyncMock(return_value=[]), get_commands=lambda: commands)
        sync = CommandSynchronizer(tree)
        sync.ready = True
        with pytest.raises(RuntimeError):
            await sync.sync()
        assert not sync.synced and not sync.syncing
    asyncio.run(exercise())
