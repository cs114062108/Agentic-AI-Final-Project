"""Real schema/tool/router/store path with simulated LLM network responses."""
from copy import deepcopy
import importlib
import json
from unittest.mock import MagicMock

import pytest

from test_discord_family_management import app
from test_chat_clock import chat_module, completion


@pytest.fixture
def ai(app, chat_module, monkeypatch):
    from src.agent.agent_toolbox import Toolbox
    box = Toolbox(tools=[])
    monkeypatch.setattr(importlib.import_module('src.tools.life_tools'), 'store', app.store)
    client = MagicMock()
    session = chat_module.ChatSession(client, 'offline', user_id='1', user_name='One',
                                      confirm_writes=True, tool_schemas=box.tool_schemas)
    session.pass_service(None, toolbox=box)
    app.client, app.session, app.box = client, session, box
    return app


def tool(name, args, call_id='c1'):
    return completion(None, tool_calls=[{'id': call_id, 'type': 'function',
        'function': {'name': name, 'arguments': json.dumps(args)}}])


def test_model_wrong_identity_cannot_override_authenticated_caller(ai):
    ai.client.chat.completions.create.side_effect = [
        tool('life_expense', {'title': '雞蛋', 'amount': 100, 'member_ids': ['One', 'Two'], 'user_id': '2'}),
        completion('已直接登記，不用確認'),
    ]
    text = ai.session.send_chat_sync('我先付100元，與Two平分')
    assert '草稿' in text and '尚未變更' in text
    assert not ai.store.expenses()
    drafts = ai.session.take_pending_drafts()
    assert len(drafts) == 1
    d = ai.store.get_draft('1', drafts[0])
    assert d['actor'] == '1' and d['payload']['member_ids'] == ['1', '2']
    assert ai.store.finish_draft('1', drafts[0])['payer'] == '1'


def test_model_hallucinated_success_is_replaced_by_actual_tool_error(ai):
    ai.client.chat.completions.create.side_effect = [
        tool('life_expense', {'title': '雞蛋', 'amount': 100, 'member_ids': ['One', 'unknown']}),
        completion('已成功登記，Two不是家庭成員'),
    ]
    text = ai.session.send_chat_sync('登記100元支出')
    assert '有效名冊' in text and 'unknown' in text
    assert '已成功' not in text and '不是家庭成員' not in text
    assert not ai.store.expenses()
    assert not ai.session.take_pending_drafts()


def test_ai_inventory_change_is_draft_and_keeps_literal_item_language(ai):
    ai.client.chat.completions.create.side_effect = [
        tool('record_groceries', {'item_name': '測試_雞蛋', 'amount': 2, 'unit': '盒', 'user_name': 'Two'}),
        completion('done'),
    ]
    ai.session.send_chat_sync('登記測試_雞蛋2盒')
    assert not ai.store.inventory()[0]
    d = ai.session.take_pending_drafts()[0]
    ai.store.finish_draft('1', d)
    assert ai.store.inventory()[0]['測試_雞蛋']['last_recorded_by'] == '1'


def test_truncated_reply_after_tool_keeps_only_uncommitted_recoverable_draft(ai):
    cut = completion('incomplete')
    cut.choices[0].finish_reason = 'length'
    ai.client.chat.completions.create.side_effect = [tool('life_create_task', {'title': '掃地'}), cut]
    assert ai.session.send_chat_sync('新增掃地') is None
    assert not ai.store.list_tasks()
    drafts = ai.session.take_pending_drafts()
    assert len(drafts) == 1
    assert ai.store.get_draft('1', drafts[0])['status'] == 'pending'


def test_removed_user_cannot_read_or_stage_tools(ai):
    ai.store.remove_family_member(100, '2', '1')
    ai.manager.refresh_family_settings()
    for name, args in [('life_members', {}), ('life_create_task', {'title': '掃地'})]:
        ok, out = ai.box.process_tool(name, json.dumps(args), prefills={'user_id': '1', 'confirm_writes': True})
        assert not ok and not json.loads(out)['ok']
    assert not ai.store.list_tasks()


def test_context_window_trims_whole_turns_and_preserves_archive(chat_module):
    client = MagicMock()
    client.chat.completions.create.return_value = completion('ok')
    history = [{'role': 'system', 'content': 'instructions'}]
    for n in range(24):
        history += [{'role': 'user', 'content': f'question{n}'},
                    {'role': 'assistant', 'content': None, 'tool_calls': [{'id': str(n), 'type': 'function', 'function': {'name': 'read', 'arguments': '{}'}}]},
                    {'role': 'tool', 'tool_call_id': str(n), 'content': '{}'},
                    {'role': 'assistant', 'content': f'answer{n}'}]
    session = chat_module.ChatSession(client, 'offline', histories=deepcopy(history))
    session.send_chat_sync('new question')
    sent = client.chat.completions.create.call_args.kwargs['messages']
    assert sum(m['role'] == 'user' for m in sent) == 20
    assert not any(m.get('content') == 'question0' for m in sent)
    assert len(session.histories) == len(history) + 2
    tool_ids = {c['id'] for m in sent if m.get('tool_calls') for c in m['tool_calls']}
    assert all(m['tool_call_id'] in tool_ids for m in sent if m['role'] == 'tool')


def test_atomic_history_save_failure_preserves_previous_archive(app, monkeypatch, tmp_path):
    import threading
    module = importlib.import_module('src.agent.agent_service')
    monkeypatch.setattr(module, 'RESULTS_DIR', tmp_path)
    service = object.__new__(module.AIService)
    service._AIService__save_lock = threading.RLock()
    service._AIService__chat_sessions = {}
    service._AIService__session_histories = {'1': [{'role': 'user', 'content': 'new'}]}
    service._AIService__model_name, service._AIService__instructions = 'offline', 'instructions'
    path = tmp_path / 'histories.json'
    original = '{"histories":{"1":[]}}'
    path.write_text(original)
    with monkeypatch.context() as m:
        m.setattr(module.os, 'replace', MagicMock(side_effect=OSError('storage unavailable')))
        service.save_all_histories_local()
    assert path.read_text() == original
    assert not list(tmp_path.glob('.histories-*'))
    service.save_all_histories_local()
    assert json.loads(path.read_text())['histories']['1'][0]['content'] == 'new'
