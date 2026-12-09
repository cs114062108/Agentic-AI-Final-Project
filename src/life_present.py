"""Human-readable Discord presentation; machine tool JSON stays internal."""
from __future__ import annotations

import discord

from src.life_store import TZ, parse_time

COLOR = 0x73BDA3
STATUS = {'OPEN': '待認領', 'CLAIMED': '處理中', 'DONE': '已完成', 'CANCELLED': '已取消'}
OPERATIONS = {'create_task': '新增任務', 'batch_tasks': '批次採買', 'task_action': '任務操作',
              'expense': '共同分帳', 'settle': '確認收到款項', 'stock_adjust': '庫存調整',
              'stock_delete': '移除庫存品項', 'food_add': '登記食材', 'food_remove': '食材消耗',
              'threshold': '低庫存提醒', 'schedule_create': '新增週期家事', 'template_create': '新增範本',
              'expense_void': '撤銷誤登支出'}


def safe(value, limit=200):
    return discord.utils.escape_markdown(str('' if value is None else value))[:limit]


def display_time(value):
    if not value:
        return '不指定'
    try:
        return parse_time(value).astimezone(TZ).strftime('%Y/%m/%d %H:%M')
    except ValueError:
        return safe(value)


def money(value):
    return f'NT${int(value) / 100:,.2f}'


def name(store, user_id):
    if not user_id:
        return '尚未認領'
    family = store.family_snapshot() or {}
    member = family.get('members', {}).get(str(user_id))
    if member:
        result = member.get('alias') or member.get('role') or member.get('display_name') or member.get('name')
        return safe(result) + ('' if member.get('active', True) else '（已停用）')
    return safe(user_id if not str(user_id).isdigit() else '歷史成員 ' + str(user_id)[-4:])


def embed(title, description=''):
    return discord.Embed(title=str(title)[:256], description=str(description)[:4000] or None, color=COLOR)


def add_lines(card, label, lines):
    """Keep every preview row visible without exceeding a Discord field's limit."""
    chunks, current = [], ''
    for line in lines:
        if current and len(current) + len(line) + 1 > 1000:
            chunks.append(current)
            current = ''
        current += ('\n' if current else '') + line
    if current:
        chunks.append(current)
    for n, chunk in enumerate(chunks or ['目前沒有']):
        card.add_field(name=label if n == 0 else label + '（續）', value=chunk, inline=False)


def task_card(store, task):
    icon = '🛒' if task['kind'] == 'shopping' else '🧹' if task['kind'] == 'chore' else '📦'
    result = embed(icon + ' ' + str(task['title']), STATUS.get(task['status'], task['status']))
    result.add_field(name='負責人', value=name(store, task.get('assignee')), inline=True)
    result.add_field(name='期限（台灣時間）', value=display_time(task.get('due')), inline=True)
    if task.get('place'):
        result.add_field(name='地點', value=safe(task['place']), inline=True)
    if task['kind'] == 'shopping':
        result.add_field(name='採買內容', value=f"{safe(task['item'])} · {task['quantity']} {safe(task['unit'])}", inline=False)
    result.set_footer(text='任務編號 ' + task['id'])
    return result


def expense_card(store, expense):
    result = embed('共同支出 · ' + str(expense['title']))
    if expense.get('voided'):
        result.description = '已撤銷，原紀錄保留，不計入應收應付。'
    result.add_field(name='總金額', value=money(expense['cents']), inline=True)
    result.add_field(name='付款者', value=name(store, expense['payer']), inline=True)
    lines = []
    for user_id, amount in expense['shares'].items():
        label = '已撤銷' if expense.get('voided') else '本人分攤' if user_id == expense['payer'] else '已收到' if user_id in expense['settled'] else '待付款人確認收到'
        lines.append(f'{name(store, user_id)}：{money(amount)} · {label}')
    add_lines(result, '分攤明細', lines)
    result.set_footer(text='支出編號 ' + expense['id'] + ' · 結清功能只記錄收款狀態')
    return result


def dashboard_card(store, actor):
    data = store.dashboard(actor)
    result = embed('LifeTogether · 我的生活總覽')
    for label, rows in [('待認領任務', data['open_tasks']), ('本人認領任務', data['my_tasks'])]:
        lines = [f"{safe(t['title'], 100)} · {STATUS[t['status']]}" for t in rows[:5]]
        result.add_field(name=f'{label}（{len(rows)}）', value='\n'.join(lines) or '目前沒有', inline=False)
    low = [f"{safe(x['item'])}：{x['amount']} {safe(x['unit'])}，最低 {x['minimum']}" for x in data['low_stock'][:5]]
    result.add_field(name=f"低庫存（{len(data['low_stock'])}）", value='\n'.join(low)[:1024] or '目前沒有', inline=False)
    foods = [f"{safe(f['item'])} · {display_time(f['expires'])}" for f in data['foods'][:5]]
    result.add_field(name='三天內到期與已過期食材', value='\n'.join(foods)[:1024] or '目前沒有', inline=False)
    result.add_field(name='本人未結款', value=f"應收 {money(data['receivable'])} · 應付 {money(data['payable'])}", inline=False)
    return result


def inventory_card(store, rows=None, page=0, size=8):
    rows = list(store.inventory()[0].values()) if rows is None else rows
    result = embed('共同庫存', '目前沒有庫存品項。' if not rows else '')
    for row in rows[page * size:(page + 1) * size]:
        result.add_field(name=safe(row['item_name']),
                         value=f"{row['amount']} {safe(row['unit'])}\n更新者：{name(store, row['last_recorded_by'])}", inline=True)
    result.set_footer(text=f'共 {len(rows)} 項 · 第 {page + 1}/{max(1, (len(rows) + size - 1) // size)} 頁')
    return result


def result_card(store, operation, result):
    if operation in ('create_task', 'task_action'):
        return task_card(store, result)
    if operation in ('expense', 'settle', 'expense_void'):
        return expense_card(store, result)
    card = embed('✓ ' + OPERATIONS.get(operation, '操作') + '已完成')
    if operation == 'batch_tasks':
        card.description = '\n'.join(f"{safe(t['title'])} · {t['quantity']} {safe(t['unit'])}" for t in result)[:4000]
    elif operation == 'stock_adjust':
        card.description = f"{safe(result['item'])} 目前庫存：{result['amount']} {safe(result.get('unit', ''))}"
    elif operation == 'stock_delete':
        card.description = f"{safe(result['item'])}：" + ('已移除庫存列' if result['removed'] else '原本沒有此品項，庫存未變更')
    elif operation == 'food_add':
        card.description = f"{safe(result['item'])} · {result['quantity']} {safe(result['unit'])}\n保存期限：{display_time(result['expires'])}\n這是保存批次紀錄，不會另外增加共同庫存。"
    elif operation == 'threshold':
        card.description = f"{safe(result['item'])}：庫存低於 {result['minimum']} 時提醒"
    elif operation == 'schedule_create':
        card.description = f"{safe(result['title'])}\n下次建立：{display_time(result['next_run'])}"
    elif operation == 'template_create':
        card.description = '已存成常用範本：' + safe(result['name'])
    else:
        card.description = '資料已儲存，可從生活面板查看最新結果。'
    return card


def draft_card(store, draft):
    p, operation = draft['payload'], draft['operation']
    card = embed('請確認 · ' + OPERATIONS.get(operation, '生活操作'), '目前是草稿，尚未套用。')
    if operation == 'expense':
        from src.life_store import cents
        total = cents(p['amount'])
        users = sorted(p['member_ids'])
        base, remainder = divmod(total, len(users))
        card.add_field(name='支出', value=safe(p['title']) + ' · ' + money(total), inline=False)
        card.add_field(name='付款者', value=name(store, draft['actor']), inline=False)
        add_lines(card, '分攤預覽', [f'{name(store, u)}：{money(base + (i < remainder))}'
                                    for i, u in enumerate(users)])
    elif operation == 'batch_tasks':
        add_lines(card, '採買清單', [f"{safe(t['item'])} · {t.get('quantity', 1)} {safe(t.get('unit', ''))}"
                                    for t in p['items']])
    else:
        labels = {'title': '名稱', 'item': '品項', 'item_name': '品項', 'quantity': '數量', 'unit': '單位',
                  'place': '地點', 'due': '期限', 'expires': '保存期限', 'amount': '庫存增減',
                  'minimum': '最低庫存', 'clock': '建立時間', 'frequency': '週期', 'name': '範本名稱', 'weekday': '星期'}
        for key, label in labels.items():
            if key in p and p[key] != '':
                value = display_time(p[key]) if key in ('due', 'expires') else safe(p[key])
                if key == 'frequency':
                    value = {'daily': '每天', 'weekly': '每週'}.get(p[key], value)
                if key == 'weekday':
                    value = '每週' + ['一', '二', '三', '四', '五', '六', '日'][p[key]] if p.get('frequency') == 'weekly' else '每天'
                card.add_field(name=label, value=value or '不指定', inline=True)
        if operation == 'task_action':
            task = next(t for t in store.list_tasks('ALL') if t['id'] == p['task_id'])
            card.add_field(name='任務', value=safe(task['title']), inline=False)
            card.add_field(name='操作', value={'claim': '認領', 'complete': '完成', 'release': '交回待認領', 'cancel': '取消'}[p['action']])
        if operation in ('settle', 'expense_void'):
            expense = next(e for e in store.expenses() if e['id'] == p['expense_id'])
            card.add_field(name='支出名稱', value=safe(expense['title']), inline=False)
            if operation == 'settle':
                card.add_field(name='確認收到', value=name(store, p['debtor_id']) + ' · ' + money(expense['shares'][p['debtor_id']]), inline=False)
            else:
                card.add_field(name='撤銷金額', value=money(expense['cents']), inline=False)
                card.add_field(name='紀錄保留', value='只可撤銷尚未確認收款的誤登支出；原紀錄仍可查閱。', inline=False)
        if operation == 'food_remove':
            with store.state() as state:
                food = state['foods'].get(p['batch_id'], {})
            card.add_field(name='食材批次', value=safe(food.get('item', '此食材')) + ' · ' + display_time(food.get('expires')), inline=False)
    card.set_footer(text='10 分鐘內有效 · 僅發起人可確認 · 時間採台灣時間')
    return card
