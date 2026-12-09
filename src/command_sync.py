"""Synchronize only a complete command tree and retain retryable status."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone


def command_paths(commands, prefix=''):
    paths = set()
    for command in commands:
        name = (prefix + ' ' + command.name).strip()
        children = getattr(command, 'commands', None)
        if children is None:
            children = [option for option in getattr(command, 'options', [])
                        if getattr(option.type, 'value', option.type) in (1, 2)]
        if children:
            paths.update(command_paths(children, name))
        else:
            paths.add(name)
    return paths


class CommandSynchronizer:
    def __init__(self, tree):
        self.tree = tree
        self.ready = False
        self.synced = False
        self.syncing = False
        self.last_error = ''
        self.last_success = ''
        self.remote_paths = set()
        self._lock = asyncio.Lock()

    async def sync(self, force=False):
        async with self._lock:
            if not self.ready:
                self.last_error = '功能模組尚未完整載入'
                return None
            if self.synced and not force:
                return None
            self.syncing = True
            try:
                commands = await self.tree.sync()
                actual = command_paths(commands)
                expected = command_paths(self.tree.get_commands())
                if actual != expected:
                    raise RuntimeError('Discord 回傳的指令清單與本機不一致')
                self.remote_paths = actual
                self.synced = True
                self.last_error = ''
                self.last_success = datetime.now(timezone.utc).isoformat()
                return commands
            except Exception as error:
                self.synced = False
                self.last_error = type(error).__name__ + ': ' + str(error)
                raise
            finally:
                self.syncing = False

    async def inspect_remote(self):
        commands = await self.tree.fetch_commands()
        self.remote_paths = command_paths(commands)
        self.synced = self.remote_paths == command_paths(self.tree.get_commands())
        return self.synced
