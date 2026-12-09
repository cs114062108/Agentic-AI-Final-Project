"""Verify the clock actually sent to the model, without contacting external services."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from openai.types.chat import ChatCompletionMessage


@pytest.fixture
def chat_module(monkeypatch):
    monkeypatch.setenv('DEVELOPMENT_SERVER_ID', '100')
    return importlib.import_module('src.chats.chat_session')


def completion(content='收到', *, tool_calls=None):
    message = ChatCompletionMessage(role='assistant', content=content, tool_calls=tool_calls)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason='tool_calls' if tool_calls else 'stop')],
        usage=SimpleNamespace(completion_tokens=10),
    )


def freeze_clock(module, monkeypatch, initial):
    clock = SimpleNamespace(value=datetime.fromisoformat(initial))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.value.astimezone(tz) if tz else clock.value.replace(tzinfo=None)

    monkeypatch.setattr(module, 'datetime', Clock)
    return clock


def runtime_message(messages):
    clocks = [m for m in messages if m['role'] == 'system'
              and m['content'].startswith('Authoritative runtime clock')]
    assert len(clocks) == 1
    return clocks[0]['content']


@pytest.mark.parametrize('utc_time,today,tomorrow,local_hour', [
    ('2026-12-09T03:37:00+00:00', '2026-12-09', '2026-12-10', '11:37:00'),
    ('2026-12-09T16:01:00+00:00', '2026-12-10', '2026-12-11', '00:01:00'),
    ('2026-12-31T17:00:00+00:00', '2027-01-01', '2027-01-02', '01:00:00'),
    ('2028-02-28T04:00:00+00:00', '2028-02-28', '2028-02-29', '12:00:00'),
    ('2027-01-31T04:00:00+00:00', '2027-01-31', '2027-02-01', '12:00:00'),
])
def test_request_contains_current_taiwan_clock(chat_module, monkeypatch, utc_time, today, tomorrow, local_hour):
    freeze_clock(chat_module, monkeypatch, utc_time)
    client = MagicMock()
    client.chat.completions.create.return_value = completion()
    history = [
        {'role': 'system', 'content': 'Family assistant'},
        {'role': 'user', 'content': 'Old example: 2023-10-07T18:00:00'},
        {'role': 'assistant', 'content': 'Old conversation'},
    ]
    original = deepcopy(history)
    session = chat_module.ChatSession(client, 'offline', histories=history, user_id='1',
                                      state_provider=lambda _: 'Household state')
    request = '請建立明天下午六點倒垃圾的任務'
    assert session.send_chat_sync(request) == '收到'
    messages = client.chat.completions.create.call_args.kwargs['messages']
    clock = runtime_message(messages)
    assert f'Current local datetime: {today}T{local_hour}+08:00' in clock
    assert f'Today: {today}' in clock
    assert f'Tomorrow: {tomorrow}' in clock
    assert messages[-1] == {'role': 'user', 'content': request}
    assert any(m['content'] == 'Household state' for m in messages)
    assert history == original
    assert all(not str(m.get('content')).startswith('Authoritative runtime clock')
               for m in session.histories)


def test_same_session_refreshes_date_on_next_turn(chat_module, monkeypatch):
    clock = freeze_clock(chat_module, monkeypatch, '2026-12-09T15:59:00+00:00')
    client = MagicMock()
    client.chat.completions.create.return_value = completion()
    session = chat_module.ChatSession(client, 'offline')
    assert session.send_chat_sync('明天下午六點') == '收到'
    first = runtime_message(client.chat.completions.create.call_args.kwargs['messages'])
    clock.value += timedelta(minutes=2)
    assert session.send_chat_sync('現在的明天呢？') == '收到'
    second = runtime_message(client.chat.completions.create.call_args.kwargs['messages'])
    assert 'Tomorrow: 2026-12-10' in first
    assert 'Tomorrow: 2026-12-11' in second


def test_tool_retry_keeps_turn_date_and_past_deadline_is_rejected(chat_module, monkeypatch, tmp_path):
    from src import life_store
    clock = freeze_clock(chat_module, monkeypatch, '2026-12-09T15:59:00+00:00')
    monkeypatch.setattr(life_store, 'now', lambda: clock.value)
    store = life_store.LifeStore(tmp_path / 'tasks.sqlite3')
    requests = []

    def tool_response(due, call_id):
        return completion(None, tool_calls=[{
            'id': call_id, 'type': 'function', 'function': {
                'name': 'life_create_task',
                'arguments': json.dumps({'title': '測試：倒垃圾', 'due': due}),
            },
        }])

    replies = iter([
        tool_response('2023-10-07T18:00:00+08:00', 'past'),
        tool_response('2026-12-10T18:00:00+08:00', 'corrected'),
        completion('已建立任務'),
    ])

    def create(**kwargs):
        requests.append(deepcopy(kwargs['messages']))
        # A tool round can cross midnight; the user's original "tomorrow" stays fixed.
        clock.value += timedelta(minutes=2)
        return next(replies)

    class Toolbox:
        def process_tool(self, name, arguments, *, prefills, undo_stack):
            assert name == 'life_create_task'
            try:
                task = store.create_task(prefills['user_id'], **json.loads(arguments))
                result = {'ok': True, 'data': task}
            except life_store.LifeError as error:
                result = {'ok': False, 'error': str(error)}
            return True, json.dumps(result, ensure_ascii=False)

        def rollback(self, undo_stack):
            pytest.fail('Successful test conversation must not roll back')

    client = MagicMock()
    client.chat.completions.create.side_effect = create
    session = chat_module.ChatSession(client, 'offline', user_id='1')
    session.pass_service(None, toolbox=Toolbox())
    assert session.send_chat_sync('請建立明天下午六點的倒垃圾任務') == '已建立任務'
    assert len(requests) == 3
    assert all('Tomorrow: 2026-12-10' in runtime_message(messages) for messages in requests)
    rejected = next(m for m in requests[1] if m['role'] == 'tool')
    assert json.loads(rejected['content']) == {'ok': False, 'error': '截止時間必須在未來'}
    tasks = store.list_tasks()
    assert len(tasks) == 1
    assert tasks[0]['due'] == '2026-12-10T10:00:00+00:00'
