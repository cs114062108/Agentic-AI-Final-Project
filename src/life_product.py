"""Durable product operations. This mixin uses LifeStore's atomic transaction."""
from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import json
import re


class ProductStore:
    @staticmethod
    def _product(state):
        for name in ('drafts', 'requests', 'templates', 'schedules', 'panels'):
            state.setdefault(name, {})
        if not state.get('product_seeded'):
            state['templates'].update({
                'starter-trash': {'id': 'starter-trash', 'name': '倒垃圾', 'owner': '',
                                  'task': {'title': '倒垃圾', 'kind': 'chore'}},
                'starter-clean': {'id': 'starter-clean', 'name': '掃地', 'owner': '',
                                  'task': {'title': '掃地', 'kind': 'chore'}},
                'starter-eggs': {'id': 'starter-eggs', 'name': '買雞蛋', 'owner': '',
                                 'task': {'title': '採買：雞蛋', 'kind': 'shopping',
                                          'item': '雞蛋', 'quantity': 1, 'unit': '盒'}},
            })
            state['product_seeded'] = True
        return state

    def ensure_product(self):
        with self.state(True) as state:
            self._product(state)

    def product_snapshot(self):
        with self.state() as state:
            self._product(state)
            return {name: state[name] for name in ('templates', 'schedules', 'panels')}

    def active_members(self):
        with self.state() as state:
            return [dict(m) for m in (state.get('family') or {}).get('members', {}).values()
                    if m.get('active', True)]

    def resolve_members(self, value, actor=None):
        from src.life_input import member_refs
        return member_refs(value, self.active_members(), actor)

    def resolve_task(self, reference):
        from src.life_store import LifeError
        from src.life_input import clean
        value = clean(reference)
        with self.state() as state:
            if value in state['tasks']:
                return value
            matches = [t['id'] for t in state['tasks'].values()
                       if clean(t['title']).casefold() == value.casefold()]
            if len(matches) == 1:
                return matches[0]
            raise LifeError('找不到唯一對應的任務，請從任務卡選取。')

    def normalize_operation(self, actor, operation, payload, *, reference=None, prompt=''):
        from src.life_store import LifeError, positive, cents, text
        from src.life_input import deadline, relative_from_prompt
        p = dict(payload)
        allowed = {
            'create_task': {'title', 'kind', 'place', 'due', 'item', 'quantity', 'unit', 'effort'},
            'batch_tasks': {'items'},
            'task_action': {'task_id', 'action'},
            'expense': {'title', 'amount', 'member_ids', 'task_id'},
            'settle': {'expense_id', 'debtor_id'},
            'stock_adjust': {'item_name', 'amount', 'unit'},
            'stock_delete': {'item_name'},
            'food_add': {'item', 'quantity', 'unit', 'expires'},
            'food_remove': {'batch_id', 'quantity'},
            'threshold': {'item', 'minimum', 'place', 'unit'},
            'schedule_create': {'title', 'frequency', 'clock', 'weekday', 'place'},
            'template_create': {'name', 'task'},
            'expense_void': {'expense_id'},
        }
        if operation not in allowed or set(p) - allowed[operation]:
            raise LifeError('操作格式無法辨識，請從生活面板重新開啟。')
        if operation == 'create_task':
            p.setdefault('kind', 'chore')
            if p['kind'] not in ('chore', 'shopping', 'errand'):
                raise LifeError('請選擇家事、採買或代辦。')
            if any(word in prompt for word in ('不設定截止時間', '不指定期限', '不設期限')):
                p['due'] = ''
            else:
                relative = relative_from_prompt(prompt, reference)
                p['due'] = relative or deadline(p.get('due', ''), reference)
            if p['kind'] == 'shopping':
                positive(p.get('quantity', 1))
                p.setdefault('title', '採買：' + str(p.get('item', '')))
                p['item'] = text(p.get('item'), '品項')
                p['unit'] = text(p.get('unit') or '個', '單位', 20)
            p['title'] = text(p.get('title'), '任務名稱')
            p['place'] = text(p['place'], '地點') if p.get('place') else ''
        elif operation == 'batch_tasks':
            if not isinstance(p.get('items'), list) or not 1 <= len(p['items']) <= 20:
                raise LifeError('每批請提供 1–20 個採買品項。')
            p['items'] = [self.normalize_operation(actor, 'create_task', row, reference=reference)
                          for row in p['items']]
            if any(row['kind'] != 'shopping' for row in p['items']):
                raise LifeError('批次清單僅接受採買品項。')
        elif operation == 'task_action':
            p['task_id'] = self.resolve_task(p['task_id'])
            p['action'] = {'認領': 'claim', '完成': 'complete', '釋出': 'release',
                           '取消': 'cancel'}.get(p['action'], p['action'])
            if p['action'] not in ('claim', 'complete', 'release', 'cancel'):
                raise LifeError('請選擇認領、完成、交回待認領或取消。')
            with self.state() as state:
                t = self._task(state, p['task_id'])
                own = t['assignee'] == str(actor)
                valid = {'claim': t['status'] == 'OPEN' or (t['status'] == 'CLAIMED' and own),
                         'complete': t['status'] in ('CLAIMED', 'DONE') and own,
                         'release': t['status'] == 'CLAIMED' and own,
                         'cancel': t['status'] in ('OPEN', 'CLAIMED') and t['owner'] == str(actor)}
                if not valid[p['action']]:
                    raise LifeError('目前狀態或負責人不允許這項操作，請從最新任務卡選擇。')
        elif operation == 'expense':
            p['title'] = text(p.get('title'), '支出名稱')
            cents(p['amount'])
            p['member_ids'] = self.resolve_members(p['member_ids'], actor)
            if str(actor) not in p['member_ids']:
                raise LifeError('分攤成員需包含你本人，付款者會使用目前操作者。')
            if p.get('task_id'):
                p['task_id'] = self.resolve_task(p['task_id'])
                with self.state() as state:
                    task = self._task(state, p['task_id'])
                    if task['status'] != 'DONE' or task['assignee'] != str(actor):
                        raise LifeError('只能對本人已完成任務登記支出。')
                    if any(e.get('task_id') == p['task_id'] and not e.get('voided') for e in state['expenses'].values()):
                        raise LifeError('這筆採買已登記支出，請先查看分帳清單。')
        elif operation in ('settle', 'expense_void'):
            if operation == 'settle':
                p['debtor_id'] = self.resolve_members([p['debtor_id']], actor)[0]
            with self.state() as state:
                ref = str(p['expense_id']).strip()
                if ref not in state['expenses']:
                    matches = [e['id'] for e in state['expenses'].values() if e['title'] == ref]
                    if len(matches) != 1:
                        raise LifeError('請從分帳清單選擇要結清的支出。')
                    ref = matches[0]
                p['expense_id'] = ref
                expense = state['expenses'][ref]
                if expense['payer'] != str(actor):
                    raise LifeError('只有付款人可以確認收款或撤銷支出。')
                if expense.get('voided'):
                    raise LifeError('這筆支出已撤銷，請查看最新分帳清單。')
                if operation == 'settle' and (p['debtor_id'] not in expense['shares'] or p['debtor_id'] == str(actor)):
                    raise LifeError('請選擇這筆支出的其他分攤成員。')
                if operation == 'expense_void' and expense['settled']:
                    raise LifeError('這筆已有確認收款，不能直接撤銷。')
        elif operation == 'food_add':
            p['expires'] = deadline(p['expires'], reference, required=True)
            positive(p['quantity'])
        elif operation == 'food_remove':
            positive(p['quantity'])
        elif operation == 'schedule_create':
            if p.get('frequency') not in ('daily', 'weekly') or isinstance(p.get('weekday', 0), bool) or not isinstance(p.get('weekday', 0), int) or not 0 <= p.get('weekday', 0) <= 6:
                raise LifeError('請選擇每天或每週，並選擇有效星期。')
            if not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d', str(p.get('clock', ''))):
                raise LifeError('時間請填 HH:MM，例如 18:00。')
            p['title'] = text(p.get('title'), '家事名稱')
        return p

    def _apply_operation(self, actor, operation, p):
        from src.life_store import LifeError
        if operation == 'create_task':
            return self.create_task(actor, **p)
        if operation == 'batch_tasks':
            return [self.create_task(actor, **row) for row in p['items']]
        if operation == 'task_action':
            return self.transition(actor, p['task_id'], p['action'])
        if operation == 'expense':
            return self.expense(actor, p['title'], p['amount'], p['member_ids'], p.get('task_id', ''))
        if operation == 'settle':
            return self.settle(actor, p['expense_id'], p['debtor_id'])
        if operation == 'expense_void':
            return self.void_expense(actor, p['expense_id'])
        if operation == 'stock_adjust':
            quantity = self.adjust_stock(p['item_name'], p['amount'], p.get('unit', ''), actor)
            row = next(r for r in self.inventory()[0].values() if r['item_name'].casefold() == p['item_name'].strip().casefold())
            return {'item': row['item_name'], 'amount': quantity, 'unit': row['unit']}
        if operation == 'stock_delete':
            ok, previous = self.delete_stock(p['item_name'], actor)
            return {'removed': ok, 'item': p['item_name'], 'previous': previous}
        if operation == 'food_add':
            return self.add_food(actor, p['item'], p['quantity'], p['unit'], p['expires'])
        if operation == 'food_remove':
            return self.consume_food(actor, p['batch_id'], p['quantity'])
        if operation == 'threshold':
            self.threshold(p['item'], p['minimum'], p.get('place', ''), p.get('unit', ''))
            return p
        if operation == 'schedule_create':
            return self.create_schedule(actor, **p)
        if operation == 'template_create':
            return self.save_template(actor, p['name'], p['task'])
        raise LifeError('這個操作目前不支援。')

    def execute_operation(self, actor, operation, payload, request_id):
        """Exactly-once retry for the same form/draft, atomic even for a batch."""
        from src.life_store import LifeError
        with self.state(True) as state:
            self._require_active_actor(state, actor)
            self._product(state)
            fingerprint = hashlib.sha256(json.dumps([operation, payload], sort_keys=True,
                                                     ensure_ascii=False).encode()).hexdigest()
            key = str(actor) + ':' + str(request_id)
            previous = state['requests'].get(key)
            if previous:
                if previous['fingerprint'] != fingerprint:
                    raise LifeError('這個表單已送出其他內容，請重新開啟表單。')
                return previous['result']
            p = self.normalize_operation(actor, operation, payload)
            result = self._apply_operation(str(actor), operation, p)
            state['requests'][key] = {'fingerprint': fingerprint, 'result': result}
            while len(state['requests']) > 200:
                del state['requests'][next(iter(state['requests']))]
            return result

    def create_draft(self, actor, operation, payload, *, reference=None, prompt=''):
        from src.life_store import LifeError, now, iso, uid, parse_time
        with self.state(True) as state:
            self._require_active_actor(state, actor)
            self._product(state)
            p = self.normalize_operation(actor, operation, payload, reference=reference, prompt=prompt)
            for key, value in list(state['drafts'].items()):
                if parse_time(value['expires']) < now() - timedelta(hours=1):
                    del state['drafts'][key]
            existing = next((d for d in state['drafts'].values() if d['actor'] == str(actor)
                             and d['status'] == 'pending' and d['operation'] == operation
                             and d['payload'] == p and parse_time(d['expires']) > now()), None)
            if existing:
                return existing
            if sum(d['actor'] == str(actor) and d['status'] == 'pending' and parse_time(d['expires']) > now()
                   for d in state['drafts'].values()) >= 20:
                raise LifeError('待確認草稿較多，請先確認或取消原本的草稿。')
            draft = {'id': uid(), 'actor': str(actor), 'operation': operation, 'payload': p, 'revision': 0,
                     'status': 'pending', 'expires': iso(now() + timedelta(minutes=10))}
            state['drafts'][draft['id']] = draft
            return draft

    def get_draft(self, actor, draft_id):
        from src.life_store import LifeError, now, parse_time
        with self.state() as state:
            self._require_active_actor(state, actor)
            draft = state.get('drafts', {}).get(draft_id)
            if not draft or draft['actor'] != str(actor):
                raise LifeError('找不到你的草稿，請重新開啟操作。')
            if draft['status'] != 'committed' and parse_time(draft['expires']) <= now():
                raise LifeError('草稿已逾時，請重新開啟表單或再告訴我一次。')
            return draft

    def finish_draft(self, actor, draft_id, *, cancel=False, expected_revision=None):
        from src.life_store import LifeError
        with self.state(True) as state:
            draft = self.get_draft(actor, draft_id)
            if expected_revision is not None and draft.get('revision', 0) != expected_revision:
                raise LifeError('草稿內容已更新，請使用最新卡片確認。')
            if draft['status'] == 'committed':
                if cancel:
                    raise LifeError('這份草稿已確認套用，不能再取消。請從最新任務或帳單進行後續操作。')
                return draft['result']
            if draft['status'] != 'pending':
                raise LifeError('這份草稿已取消。')
            if cancel:
                draft['status'] = 'cancelled'
                return None
            result = self.execute_operation(actor, draft['operation'], draft['payload'], 'draft:' + draft_id)
            draft.update(status='committed', result=result)
            return result

    def update_draft(self, actor, draft_id, payload, revision):
        from src.life_store import LifeError
        with self.state(True):
            draft = self.get_draft(actor, draft_id)
            if draft['status'] != 'pending' or draft.get('revision', 0) != revision:
                raise LifeError('草稿已更新或完成，請重新開啟。')
            draft['payload'] = self.normalize_operation(actor, draft['operation'], payload)
            draft['revision'] = revision + 1
            return draft

    def save_panel(self, guild_id, channel_id, message_id):
        with self.state(True) as state:
            self._product(state)
            state['panels'][str(message_id)] = {'guild_id': str(guild_id), 'channel_id': str(channel_id),
                                               'message_id': str(message_id)}
            while len(state['panels']) > 10:
                del state['panels'][next(iter(state['panels']))]

    def void_expense(self, actor, expense_id):
        from src.life_store import LifeError, now, iso
        with self.state(True) as state:
            self._require_active_actor(state, actor)
            expense = state['expenses'].get(expense_id)
            if not expense or expense['payer'] != str(actor):
                raise LifeError('只有付款人可以撤銷自己誤登的支出。')
            if expense.get('voided'):
                return expense
            if expense['settled']:
                raise LifeError('這筆已有確認收款，請保留紀錄並另行核對，不能直接撤銷。')
            expense.update(voided=True, voided_at=iso(now()), voided_by=str(actor))
            self.log(state, actor, 'expense_void', expense_id)
            return expense

    def save_task_message(self, task_id, channel_id, message_id):
        with self.state(True) as state:
            state.setdefault('task_messages', {})[task_id] = {
                'channel_id': str(channel_id), 'message_id': str(message_id)}

    def save_template(self, actor, name, task):
        from src.life_store import LifeError, text, uid
        p = self.normalize_operation(actor, 'create_task', {**task, 'due': ''})
        with self.state(True) as state:
            self._require_active_actor(state, actor)
            self._product(state)
            name = text(name, '範本名稱', 80)
            if any(t['name'].casefold() == name.casefold() for t in state['templates'].values()):
                raise LifeError('已有同名範本，請換一個名稱。')
            if len(state['templates']) >= 100:
                raise LifeError('範本已達 100 個，請先整理舊範本。')
            template = {'id': uid(), 'name': name, 'owner': str(actor), 'task': p}
            state['templates'][template['id']] = template
            return template

    def delete_template(self, actor, template_id, manager=False):
        from src.life_store import LifeError
        with self.state(True) as state:
            self._require_active_actor(state, actor)
            template = state.get('templates', {}).get(template_id)
            if not template or (template['owner'] != str(actor) and not manager):
                raise LifeError('僅範本建立者或管理者可以刪除。')
            del state['templates'][template_id]

    @staticmethod
    def _next_slot(job, after, *, previous=False):
        from src.life_store import TZ
        local = after.astimezone(TZ)
        hour, minute = map(int, job['time'].split(':'))
        candidate = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if job['frequency'] == 'weekly':
            if previous:
                candidate -= timedelta(days=(candidate.weekday() - job['weekday']) % 7)
            else:
                candidate += timedelta(days=(job['weekday'] - candidate.weekday()) % 7)
        step = timedelta(days=7 if job['frequency'] == 'weekly' else 1)
        if previous and candidate > local:
            candidate -= step
        if not previous and candidate <= local:
            candidate += step
        return candidate

    def create_schedule(self, actor, title, frequency, clock, weekday=0, place=''):
        from src.life_store import LifeError, text, now, iso, uid
        if frequency not in ('daily', 'weekly') or not isinstance(weekday, int) or not 0 <= weekday <= 6:
            raise LifeError('請選擇每天或每週，並選擇有效星期。')
        if not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d', clock):
            raise LifeError('時間請填 HH:MM，例如 18:00（台灣時間）。')
        with self.state(True) as state:
            self._require_active_actor(state, actor)
            self._product(state)
            if len(state['schedules']) >= 100:
                raise LifeError('週期家事已達 100 個，請先整理舊排程。')
            job = {'id': uid(), 'owner': str(actor), 'title': text(title), 'frequency': frequency,
                   'time': clock, 'weekday': weekday, 'place': text(place) if place else '',
                   'paused': False, 'created': iso(now())}
            job['next_run'] = iso(self._next_slot(job, now()))
            state['schedules'][job['id']] = job
            self.log(state, actor, 'schedule_create', job['id'])
            return job

    def change_schedule(self, actor, job_id, action, manager=False):
        from src.life_store import LifeError, now, iso
        with self.state(True) as state:
            self._require_active_actor(state, actor)
            job = state.get('schedules', {}).get(job_id)
            if not job or (job['owner'] != str(actor) and not manager):
                raise LifeError('僅排程建立者或管理者可以調整。')
            if action == 'delete':
                del state['schedules'][job_id]
            elif action in ('pause', 'resume'):
                job['paused'] = action == 'pause'
                if action == 'resume':
                    job['next_run'] = iso(self._next_slot(job, now()))
            else:
                raise LifeError('排程操作無法辨識。')
            self.log(state, actor, 'schedule_' + action, job_id)
            return job

    def tick_schedules(self, at=None):
        from src.life_store import now, iso, parse_time
        at = at or now()
        generated = []
        with self.state(True) as state:
            self._product(state)
            for job in state['schedules'].values():
                if job['paused'] or parse_time(job['next_run']) > at:
                    continue
                member = (state.get('family') or {}).get('members', {}).get(job['owner'])
                if state.get('family') and (not member or not member['active']):
                    job['paused'] = True
                    continue
                slot = self._next_slot(job, at, previous=True)
                has_active = any(t.get('schedule_id') == job['id'] and t['status'] in ('OPEN', 'CLAIMED')
                                 for t in state['tasks'].values())
                if not has_active:
                    task = self.create_task(job['owner'], job['title'], place=job['place'])
                    task['schedule_id'] = job['id']
                    task['scheduled_for'] = iso(slot)
                    generated.append(task)
                job['last_slot'] = iso(slot)
                job['next_run'] = iso(self._next_slot(job, at))
        return generated
