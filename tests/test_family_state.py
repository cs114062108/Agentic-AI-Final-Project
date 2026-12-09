from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

import pytest

from src.life_store import LifeError, LifeStore, iso, now


@pytest.fixture
def family_store(tmp_path):
    store = LifeStore(tmp_path / 'family.sqlite3')
    store.initialize_family(100, [
        {'id': 1, 'name': 'alice', 'role': 'Alice', 'display_name': 'Discord Alice'},
        {'id': 2, 'name': 'bob', 'role': 'Bob', 'display_name': 'Discord Bob'},
        {'id': 3, 'name': 'carol', 'role': 'Carol', 'display_name': 'Carol'},
    ], 200)
    return store


def test_upgrade_preserves_existing_life_data_and_imports_once(tmp_path):
    store = LifeStore(tmp_path / 'legacy.sqlite3')
    store.seed_stock([{'item_name': 'milk', 'amount': 3, 'unit': 'bottles'}])
    task = store.create_task('1', 'existing task')
    food = store.add_food('1', 'egg', 2, 'boxes', iso(now() + timedelta(days=1)))
    expense = store.expense('1', 'existing expense', 10, ['1', '2'])
    members = [{'id': 1, 'name': 'a', 'role': '稱呼', 'joined_time': 'old'}] * 2
    first = store.initialize_family(100, members, 200, 201)
    second = LifeStore(store.path).initialize_family(100, [], 999, 999)
    assert first == second
    assert len(first['members']) == 1
    assert first['members']['1']['alias'] == '稱呼'
    assert first['members']['1']['joined_time'] == 'old'
    assert store.inventory()[0]['milk']['amount'] == 3
    assert store.list_tasks()[0]['id'] == task['id']
    assert store.foods()[0]['id'] == food['id']
    assert store.expenses()[0]['id'] == expense['id']


def test_setup_idempotent_and_restarts_preserve_settings(family_store):
    member = {'id': '4', 'name': 'd', 'alias': 'Dzy', 'display_name': 'Discord name'}
    first = family_store.setup_family(100, '4', member, 202)
    second = family_store.setup_family(100, '4', member, 202)
    assert first == second
    assert len(second['members']) == 4
    assert LifeStore(family_store.path).family_snapshot() == second
    with pytest.raises(LifeError):
        family_store.setup_family(100, '1', member, 202)


@pytest.mark.parametrize('operation', [
    lambda s: s.initialize_family(999, []),
    lambda s: s.setup_family(999, '1', {'id': '1', 'alias': 'A'}, 222),
    lambda s: s.add_family_member(999, '1', {'id': '4', 'alias': 'D'}),
    lambda s: s.rename_family_member(999, '1', '2', 'B'),
    lambda s: s.remove_family_member(999, '1', '2'),
    lambda s: s.change_family_channel(999, '1', 222),
    lambda s: s.configure_reminders(999, '1', {'enabled': False}),
])
def test_other_household_cannot_mutate(family_store, operation):
    before = family_store.family_snapshot()
    with pytest.raises(LifeError):
        operation(family_store)
    assert family_store.family_snapshot() == before


def test_alias_is_separate_and_unique(family_store):
    family_store.rename_family_member(100, '1', '2', '  小明  ')
    member = family_store.family_snapshot()['members']['2']
    assert member['alias'] == '小明'
    assert member['display_name'] == 'Discord Bob'
    assert member['name'] == 'bob'
    with pytest.raises(LifeError):
        family_store.rename_family_member(100, '1', '3', '小明')
    assert family_store.family_snapshot()['history'][-1]['actor'] == '1'


def test_remove_checks_claims_and_preserves_history(family_store):
    task = family_store.create_task('1', 'task')
    family_store.transition('2', task['id'], 'claim')
    with pytest.raises(LifeError):
        family_store.remove_family_member(100, '1', '2')
    family_store.transition('2', task['id'], 'complete')
    family_store.remove_family_member(100, '1', '2')
    assert not family_store.family_snapshot()['members']['2']['active']
    assert family_store.list_tasks('DONE')[0]['assignee'] == '2'
    with pytest.raises(LifeError):
        family_store.create_task('2', 'after removal')
    with pytest.raises(LifeError):
        family_store.dashboard('2')
    # A restart must never regrant access from legacy Sheets rows.
    family_store.initialize_family(100, [{'id': 2, 'name': 'bob', 'role': 'Bob'}], 200)
    assert not family_store.family_snapshot()['members']['2']['active']
    family_store.add_family_member(100, '1', {'id': '2', 'name': 'bob', 'alias': 'Bob'})
    assert family_store.family_snapshot()['members']['2']['active']
    assert family_store.list_tasks('DONE')[0]['assignee'] == '2'


def test_removal_blocks_unsettled_gross_even_if_net_is_zero(family_store):
    one = family_store.expense('1', 'one', 20, ['1', '2'])
    two = family_store.expense('2', 'two', 20, ['1', '2'])
    assert all(value == 0 for value in family_store.balances().values())
    with pytest.raises(LifeError):
        family_store.remove_family_member(100, '1', '2')
    family_store.settle('1', one['id'], '2')
    family_store.settle('2', two['id'], '1')
    family_store.remove_family_member(100, '1', '2')
    assert len(family_store.expenses()) == 2


def test_zero_cent_share_does_not_block_removal(family_store):
    family_store.expense('1', 'one cent', '0.01', ['1', '2', '3'])
    assert family_store.member_removal_blockers('3')['expenses'] == []
    family_store.remove_family_member(100, '1', '3')


def test_remove_vs_claim_is_one_consistent_transaction(family_store):
    task = family_store.create_task('1', 'race')
    barrier = Barrier(2)
    def perform(operation):
        barrier.wait()
        try:
            operation()
            return True
        except LifeError:
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(perform, lambda: family_store.transition('2', task['id'], 'claim')),
            pool.submit(perform, lambda: family_store.remove_family_member(100, '1', '2')),
        ]
        assert sum(f.result() for f in futures) == 1
    active = family_store.family_snapshot()['members']['2']['active']
    assert (family_store.list_tasks()[0]['status'] == 'CLAIMED') == active


def test_stale_confirmation_is_rejected(family_store):
    revision = family_store.family_snapshot()['revision']
    family_store.rename_family_member(100, '1', '2', 'New name')
    with pytest.raises(LifeError):
        family_store.change_family_channel(100, '1', 333, revision)
    assert family_store.family_snapshot()['chat_channel_id'] == '200'


@pytest.mark.parametrize(('local_hour', 'local_minute', 'deliver'), [
    (21, 59, True), (22, 0, False), (23, 0, False), (0, 0, False),
    (7, 59, False), (8, 0, True),
])
def test_overnight_quiet_hours(family_store, local_hour, local_minute, deliver):
    family_store.configure_reminders(100, '1', {
        'enabled': True, 'channel_id': '201', 'quiet_start': '22:00', 'quiet_end': '08:00',
    })
    at = datetime(2026, 12, 9, local_hour, local_minute, tzinfo=timezone(timedelta(hours=8)))
    assert (family_store.reminder_delivery_settings(at) is not None) == deliver


@pytest.mark.parametrize(('start', 'end'), [('25:00', '08:00'), ('9:00', '08:00'), ('22:00', ''), ('08:00', '08:00')])
def test_invalid_quiet_hours_are_atomic(family_store, start, end):
    before = family_store.family_snapshot()
    with pytest.raises(LifeError):
        family_store.configure_reminders(100, '1', {'quiet_start': start, 'quiet_end': end})
    assert family_store.family_snapshot() == before


def test_reminder_settings_persist_and_do_not_consume_quiet_alerts(family_store):
    family_store.threshold('milk', 2)
    family_store.configure_reminders(100, '1', {'enabled': True, 'channel_id': '201'})
    assert LifeStore(family_store.path).reminder_delivery_settings()['channel_id'] == '201'
    family_store.configure_reminders(100, '1', {'enabled': False})
    assert family_store.reminder_delivery_settings() is None
    assert len(family_store.reminders()) == 1


def test_dashboard_has_separate_receivable_and_payable(family_store):
    task = family_store.create_task('1', 'pending')
    claimed = family_store.create_task('1', 'claimed')
    family_store.transition('2', claimed['id'], 'claim')
    family_store.threshold('milk', 3)
    family_store.add_food('1', 'eggs', 2, 'boxes', iso(now() + timedelta(days=1)))
    family_store.expense('1', 'one', 20, ['1', '2'])
    family_store.expense('2', 'two', 20, ['1', '2'])
    dashboard = family_store.dashboard('2')
    assert dashboard['open_tasks'][0]['id'] == task['id']
    assert dashboard['my_tasks'][0]['id'] == claimed['id']
    assert dashboard['low_stock'][0]['item'] == 'milk'
    assert dashboard['foods'][0]['item'] == 'eggs'
    assert dashboard['payable'] == dashboard['receivable'] == 1000
    assert family_store.storage_health()


def test_inflight_tool_transaction_rechecks_removed_actor(family_store):
    from src.life_store import tool_actor_context
    family_store.remove_family_member(100, '1', '2')
    with tool_actor_context('2'):
        with pytest.raises(LifeError):
            family_store.adjust_stock('milk', 1, actor='old alias')
    assert family_store.inventory()[0] == {}
