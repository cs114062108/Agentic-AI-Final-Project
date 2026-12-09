from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from src.life_store import LifeError, LifeStore
from src.life_input import deadline, member_refs, shopping_lines

DZY = '633995822568177674'
SKY = '1033031066409242645'


@pytest.fixture
def store(tmp_path):
    s = LifeStore(tmp_path / 'family.sqlite3')
    s.initialize_family(100, [
        {'id': DZY, 'name': 'dzy', 'display_name': 'Dzy', 'role': 'Dzy'},
        {'id': SKY, 'name': 'skytree_', 'display_name': 'SkyTree', 'role': 'SkyTree'},
    ], 200)
    return s


@pytest.mark.parametrize('refs', [
    DZY + ',' + SKY, DZY + '，' + SKY, 'Dzy、SkyTree',
    ['我', '@SkyTree'], ['<@' + DZY + '>', '<@!' + SKY + '>'],
    '["Dzy", "SkyTree"]', 'Dzy;SkyTree', ['Dzy', SKY],
])
def test_member_references_resolve_real_discord_ids(store, refs):
    assert store.resolve_members(refs, DZY) == [DZY, SKY]


def test_ambiguous_display_names_are_not_guessed():
    members = [{'id': 1, 'alias': 'A', 'display_name': 'same'},
               {'id': 2, 'alias': 'B', 'display_name': 'same'}]
    with pytest.raises(LifeError, match='不只一位'):
        member_refs(['same'], members)
    with pytest.raises(LifeError, match='浮點數'):
        member_refs([float(SKY)], members)


@pytest.mark.parametrize('value,expected', [
    ('明天下午六點', '2027-01-01T10:00:00+00:00'),
    ('明天 18:00', '2027-01-01T10:00:00+00:00'),
    ('後天上午九點半', '2027-01-02T01:30:00+00:00'),
    ('2027/01/02', '2027-01-02T15:59:00+00:00'),
    ('2027-01-02T18:00:00+08:00', '2027-01-02T10:00:00+00:00'),
])
def test_relative_and_label_dates(value, expected):
    reference = datetime(2026, 12, 31, 7, tzinfo=timezone.utc)
    assert deadline(value, reference) == expected


def test_past_date_explains_current_time():
    with pytest.raises(LifeError, match='目前台灣時間'):
        deadline('2023-10-07T18:00:00', datetime(2026, 12, 9, tzinfo=timezone.utc))


def test_batch_parsing_and_transaction_rollback(store):
    items = shopping_lines('雞蛋2盒、牛奶 1 瓶\n衛生紙 | 3 | 包')
    assert [x['quantity'] for x in items] == [2, 1, 3]
    store.create_task(DZY, 'existing', kind='shopping', item='牛奶')
    with pytest.raises(LifeError, match='已有未完成'):
        store.execute_operation(DZY, 'batch_tasks', {'items': items}, 'batch')
    assert len(store.list_tasks()) == 1  # Eggs must not be partially committed.


def test_repeated_concurrent_form_submit_only_updates_stock_once(store):
    def submit(_):
        return store.execute_operation(DZY, 'stock_adjust',
                                       {'item_name': '雞蛋', 'amount': 2, 'unit': '盒'}, 'same-form')
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(submit, range(6)))
    assert all(r['amount'] == 2 for r in results)
    assert store.inventory()[0]['雞蛋']['amount'] == 2
    with pytest.raises(LifeError, match='其他內容'):
        store.execute_operation(DZY, 'stock_adjust',
                                {'item_name': '雞蛋', 'amount': 3, 'unit': '盒'}, 'same-form')


def test_draft_requires_owner_confirmation_and_commits_once(store):
    draft = store.create_draft(DZY, 'expense', {'title': '雞蛋', 'amount': '100.01',
                                               'member_ids': ['我', 'SkyTree']})
    assert not store.expenses()
    with pytest.raises(LifeError):
        store.finish_draft(SKY, draft['id'])
    result = store.finish_draft(DZY, draft['id'], expected_revision=0)
    assert sum(result['shares'].values()) == 10001
    assert store.finish_draft(DZY, draft['id']) == result
    assert len(LifeStore(store.path).expenses()) == 1


def test_edited_draft_rejects_old_confirmation(store):
    d = store.create_draft(DZY, 'create_task', {'title': '掃地'})
    store.update_draft(DZY, d['id'], {'title': '擦桌子'}, 0)
    with pytest.raises(LifeError, match='已更新'):
        store.finish_draft(DZY, d['id'], expected_revision=0)
    task = store.finish_draft(DZY, d['id'], expected_revision=1)
    assert task['title'] == '擦桌子'


def test_removed_member_cannot_confirm_saved_draft(store):
    d = store.create_draft(SKY, 'create_task', {'title': '掃地'})
    store.remove_family_member(100, DZY, SKY)
    with pytest.raises(LifeError):
        store.finish_draft(SKY, d['id'])
    assert not store.list_tasks()


def test_explicit_no_deadline_overrides_model_stale_date(store):
    d = store.create_draft(DZY, 'create_task', {'title': '掃地', 'due': '2023-10-07T18:00:00'},
                           prompt='建立掃地任務，不設定截止時間')
    assert store.finish_draft(DZY, d['id'])['due'] == ''


def test_user_relative_time_overrides_model_wrong_year(store):
    from src.life_store import now
    ref = now()
    d = store.create_draft(DZY, 'create_task', {'title': '掃地', 'due': '2023-10-07T18:00:00'},
                           reference=ref, prompt='請建立明天下午六點掃地')
    assert d['payload']['due'] == deadline('明天下午六點', ref)


def test_schedule_catchup_restart_and_no_active_duplicates(store, monkeypatch):
    from src import life_store
    clock = datetime(2026, 12, 9, 0, tzinfo=timezone.utc)  # 08:00 Taipei
    monkeypatch.setattr(life_store, 'now', lambda: clock)
    job = store.create_schedule(DZY, '倒垃圾', 'daily', '18:00')
    clock += timedelta(days=5, hours=11)
    generated = store.tick_schedules(clock)
    assert len(generated) == 1  # Downtime does not generate five missed chores.
    assert generated[0]['schedule_id'] == job['id']
    assert not LifeStore(store.path).tick_schedules(clock)
    clock += timedelta(days=1)
    assert not store.tick_schedules(clock)  # Still-open recurrence is not duplicated.
    store.transition(DZY, generated[0]['id'], 'claim')
    store.transition(DZY, generated[0]['id'], 'complete')
    clock += timedelta(days=1)
    assert len(store.tick_schedules(clock)) == 1


def test_schedules_pause_resume_and_removal(store, monkeypatch):
    from src import life_store
    clock = datetime(2026, 12, 9, tzinfo=timezone.utc)
    monkeypatch.setattr(life_store, 'now', lambda: clock)
    job = store.create_schedule(SKY, '掃地', 'weekly', '18:00', 2)
    with pytest.raises(LifeError):
        store.change_schedule(DZY, job['id'], 'pause')
    store.change_schedule(SKY, job['id'], 'pause')
    clock += timedelta(days=8)
    assert not store.tick_schedules(clock)
    store.change_schedule(SKY, job['id'], 'resume')
    assert not store.tick_schedules(clock)
    store.remove_family_member(100, DZY, SKY)
    clock += timedelta(days=8)
    assert not store.tick_schedules(clock)
    assert store.product_snapshot()['schedules'][job['id']]['paused']


def test_templates_and_schema_upgrade_preserve_data(store):
    store.adjust_stock('雞蛋', 2, '盒', DZY)
    task = store.create_task(DZY, '買牛奶', kind='shopping', item='牛奶', unit='瓶')
    template = store.save_template(DZY, '常用牛奶', {'title': task['title'], 'kind': 'shopping',
                                                   'item': '牛奶', 'unit': '瓶'})
    store.ensure_product()
    restored = LifeStore(store.path)
    assert len(restored.list_tasks()) == 1
    assert restored.inventory()[0]['雞蛋']['amount'] == 2
    assert template['id'] in restored.product_snapshot()['templates']
    assert len(restored.active_members()) == 2


def test_void_preserves_audit_and_excludes_debt_with_corrected_task_bill(store):
    task = store.create_task(DZY, '雞蛋', kind='shopping', item='雞蛋', quantity=2, unit='盒')
    store.transition(DZY, task['id'], 'claim')
    store.transition(DZY, task['id'], 'complete')
    e = store.expense(DZY, '誤登', 200, [DZY, SKY], task['id'])
    with pytest.raises(LifeError, match='付款人'):
        store.void_expense(SKY, e['id'])
    store.void_expense(DZY, e['id'])
    assert store.balances() == {}
    assert store.dashboard(SKY)['payable'] == 0
    assert store.inventory()[0]['雞蛋']['amount'] == 2
    corrected = store.expense(DZY, '正確金額', 100, [DZY, SKY], task['id'])
    assert len(store.expenses()) == 2
    assert store.balances()[SKY] == -5000
    with store.state() as state:
        assert any(a['action'] == 'expense_void' and a['ref'] == e['id'] for a in state['audit'])
    with pytest.raises(LifeError, match='已撤銷'):
        store.settle(DZY, e['id'], SKY)
    store.settle(DZY, corrected['id'], SKY)
    with pytest.raises(LifeError, match='已有確認收款'):
        store.void_expense(DZY, corrected['id'])


def test_changed_alias_is_fresh_and_history_identity_is_stable(store):
    e = store.expense(DZY, '雞蛋', 100, [DZY, SKY])
    store.rename_family_member(100, DZY, SKY, '小樹')
    d = store.create_draft(DZY, 'expense', {'title': '牛奶', 'amount': 60, 'member_ids': '我、小樹'})
    assert d['payload']['member_ids'] == [DZY, SKY]
    assert store.expenses()[0]['shares'] == e['shares']


def test_draft_settlement_and_void_reject_other_payer_before_preview(store):
    e = store.expense(DZY, '雞蛋', 100, [DZY, SKY])
    for operation, p in [('settle', {'expense_id': e['id'], 'debtor_id': SKY}),
                         ('expense_void', {'expense_id': e['id']})]:
        with pytest.raises(LifeError, match='付款人'):
            store.create_draft(SKY, operation, p)


@pytest.mark.parametrize('weekday', ['one', True, 7, -1])
def test_schedule_rejects_invalid_weekday_before_saving(store, weekday):
    with pytest.raises(LifeError, match='有效星期'):
        store.execute_operation(DZY, 'schedule_create',
            {'title': '掃地', 'frequency': 'weekly', 'clock': '18:00', 'weekday': weekday}, 'bad-schedule')
    assert not store.product_snapshot()['schedules']


def test_deduplicated_drafts_do_not_create_second_bill(store):
    p = {'title': '雞蛋', 'amount': 100, 'member_ids': ['Dzy', 'SkyTree']}
    a = store.create_draft(DZY, 'expense', p)
    b = store.create_draft(DZY, 'expense', p)
    assert a['id'] == b['id']
    store.finish_draft(DZY, a['id'])
    store.finish_draft(DZY, b['id'])
    assert len(store.expenses()) == 1


@pytest.mark.parametrize('line', ['雞蛋 | 2', '雞蛋 -2 盒', '雞蛋1.5盒', '雞蛋 | 2 | '])
def test_batch_malformed_quantities_do_not_become_wrong_item_names(line):
    with pytest.raises(LifeError):
        shopping_lines(line)


def test_cancel_after_committed_draft_never_claims_to_undo_it(store):
    d = store.create_draft(DZY, 'expense', {'title': '雞蛋', 'amount': 100, 'member_ids': ['我', 'SkyTree']})
    store.finish_draft(DZY, d['id'])
    with pytest.raises(LifeError, match='已確認套用'):
        store.finish_draft(DZY, d['id'], cancel=True)
    assert len(store.expenses()) == 1
    assert not store.expenses()[0].get('voided')
