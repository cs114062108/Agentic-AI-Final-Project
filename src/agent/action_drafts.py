"""Map model tool calls to actor-bound, durable confirmation drafts."""
import json

TOOL_OPERATIONS = {
    'life_create_task': 'create_task', 'life_task_action': 'task_action',
    'life_expense': 'expense', 'life_settle': 'settle',
    'life_food_add': 'food_add', 'life_food_remove': 'food_remove',
    'life_set_threshold': 'threshold', 'record_groceries': 'stock_adjust',
    'delete_grocery_item': 'stock_delete', 'life_batch_shopping': 'batch_tasks',
    'life_create_schedule': 'schedule_create', 'life_use_template': 'create_task',
    'life_void_expense': 'expense_void',
}


def prepare(store, actor, tool_name, args, context):
    from src.life_store import LifeError
    from src.life_input import shopping_lines
    operation = TOOL_OPERATIONS.get(tool_name)
    if operation is None:
        return None
    sink = context.get('draft_sink', [])
    if len(sink) >= 5:
        raise LifeError('每次最多整理 5 份草稿；多個採買品項請使用批次採買。')
    payload = dict(args)
    # Identity is always supplied by the authenticated Discord caller.
    payload.pop('user_id', None)
    payload.pop('user_name', None)
    if tool_name == 'life_batch_shopping':
        payload = {'items': shopping_lines(payload['items'])}
    elif tool_name == 'life_use_template':
        templates = store.product_snapshot()['templates'].values()
        matches = [r for r in templates if r['id'] == payload['template'] or r['name'] == payload['template']]
        if len(matches) != 1:
            raise LifeError('請先查詢範本，或從常用範本選單選取。')
        payload = {**matches[0]['task'], 'due': payload.get('due', '')}
    draft = store.create_draft(actor, operation, payload,
                               reference=context.get('turn_time'), prompt=context.get('user_prompt', ''))
    if draft['id'] not in sink:
        sink.append(draft['id'])
    return json.dumps({'ok': True, 'pending_confirmation': True, 'draft_id': draft['id'],
                       'operation': operation, 'summary': draft['payload'],
                       'notice': '草稿尚未套用。請告知使用者按 Discord 卡片確認，勿聲稱已建立或完成。'},
                      ensure_ascii=False)
