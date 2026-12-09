"""Single-household durable shared-life state. No Discord or LLM dependency.
All mutations are serialized SQLite transactions; external notifications are separate.
"""
from __future__ import annotations
import json, sqlite3, os, uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path
from decimal import Decimal, InvalidOperation
from src.life_product import ProductStore

TZ = timezone(timedelta(hours=8))
class LifeError(ValueError): pass

_tool_actor = ContextVar('lifetogether_tool_actor', default=None)
_active_state = ContextVar('lifetogether_active_transaction', default=None)

@contextmanager
def tool_actor_context(actor):
    token = _tool_actor.set(actor)
    try:
        yield
    finally:
        _tool_actor.reset(token)

def current_tool_actor():
    return _tool_actor.get()

def now(): return datetime.now(timezone.utc)
def iso(t): return t.astimezone(timezone.utc).isoformat()
def parse_time(s):
    try:
        t = datetime.fromisoformat(s)
        return (t if t.tzinfo else t.replace(tzinfo=TZ)).astimezone(timezone.utc)
    except (ValueError, TypeError): raise LifeError('時間請使用 ISO 8601，例如 2026-12-09T18:00:00+08:00')
def text(s, name='文字', limit=200):
    if not isinstance(s,str) or not s.strip() or len(s.strip())>limit: raise LifeError(f'{name}不可空白或超過 {limit} 字')
    return s.strip()
def key(s): return text(s).casefold()
def positive(n):
    if isinstance(n,bool) or not isinstance(n,int) or not 0<n<=100000: raise LifeError('數量必須為正整數（1–100000）')
    return n
def uid(): return uuid.uuid4().hex[:12]
def cents(value):
    try:
        d=Decimal(str(value)); v=d*100
        if not d.is_finite() or d<=0 or v!=v.to_integral_value() or v>100000000: raise LifeError('金額須為正數、最多兩位小數，且不超過 100 萬元')
        return int(v)
    except (InvalidOperation, TypeError, ValueError): raise LifeError('金額無效')

class LifeStore(ProductStore):
    def __init__(self,path): self.path=Path(path)
    @contextmanager
    def state(self,write=False):
        active = _active_state.get()
        if active is not None and active[0] is self:
            if write and not active[2]:
                raise LifeError('不能在唯讀交易中修改資料。')
            yield active[1]
            return
        self.path.parent.mkdir(parents=True,exist_ok=True)
        c=sqlite3.connect(self.path,timeout=15)
        token = None
        try:
            c.execute('CREATE TABLE IF NOT EXISTS household (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)')
            c.commit(); c.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            row=c.execute('SELECT data FROM household WHERE id=1').fetchone()
            d=json.loads(row[0]) if row else {'stock':{},'stock_version':0,'seeded':False,'tasks':{},'trips':{},'availability':{},'expenses':{},'foods':{},'thresholds':{},'reminders':{},'audit':[]}
            actor = _tool_actor.get()
            if actor is not None:
                self._require_active_actor(d, actor)
            token = _active_state.set((self, d, write))
            if write:
                yield d
                c.execute('INSERT INTO household VALUES(1,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data',(json.dumps(d,ensure_ascii=False),))
                c.commit()
            else: yield d
        except BaseException:
            c.rollback(); raise
        finally:
            if token is not None:
                _active_state.reset(token)
            c.close()
    def log(self,d,actor,action,ref):
        d['audit'].append({'at':iso(now()),'actor':str(actor),'action':action,'ref':ref})
        d['audit']=d['audit'][-1000:]
    def seed_stock(self,rows):
        with self.state(True) as d:
            if d['seeded']: return False
            for row in rows:
                name=text(str(row['item_name'])); amount=int(row['amount'])
                if amount<0 or float(row['amount'])!=amount: raise LifeError('舊庫存存在負數或非整數，請先修正 Sheets')
                k=key(name)
                if k in d['stock']: raise LifeError('舊庫存存在重複品項')
                d['stock'][k]={'item_name':name,'amount':amount,'unit':str(row.get('unit','')),'last_recorded_by':str(row.get('last_recorded_by',''))}
            d['seeded']=True; d['stock_version']+=1
            return True
    def inventory(self):
        with self.state() as d: return {v['item_name']:v for v in d['stock'].values()},d['stock_version']
    def _adjust(self,d,item,delta,unit,actor):
        if isinstance(delta,bool) or not isinstance(delta,int) or abs(delta)>100000: raise LifeError('庫存變更須為整數')
        k=key(item); old=d['stock'].get(k); amount=(old['amount'] if old else 0)+delta
        if amount<0: raise LifeError('庫存不足，不可扣成負數')
        if old and old['unit'] and unit and old['unit']!=unit: raise LifeError('單位不一致，請先確認')
        d['stock'][k]={'item_name':old['item_name'] if old else item.strip(),'amount':amount,'unit':unit or (old['unit'] if old else ''),'last_recorded_by':str(actor)}
        d['stock_version']+=1; d['seeded']=True
        return amount
    def adjust_stock(self,item,delta,unit='',actor=''):
        with self.state(True) as d:
            result=self._adjust(d,item,delta,unit,actor); self.log(d,actor,'stock_adjust',item); return result
    def delete_stock(self,item,actor='',clear=False):
        with self.state(True) as d:
            k=key(item); old=d['stock'].get(k)
            if old is None: return False,-1
            amount=old['amount']
            if clear:
                if amount==0:return False,0
                old['amount']=0;old['last_recorded_by']=str(actor)
            else: del d['stock'][k]
            d['stock_version']+=1;self.log(d,actor,'stock_clear' if clear else 'stock_delete',item);return True,amount
    def create_task(self,actor,title,kind='chore',place='',due='',item='',quantity=1,unit='',effort=1):
        title=text(title); kind=key(kind)
        if kind not in ('shopping','chore','errand'):raise LifeError('kind 必須是 shopping / chore / errand')
        if due and parse_time(due)<=now():raise LifeError('截止時間必須在未來')
        if kind=='shopping': item=text(item,'品項');positive(quantity)
        if not isinstance(effort,int) or isinstance(effort,bool) or not 1<=effort<=5:raise LifeError('工作量須為 1–5')
        with self.state(True) as d:
            self._require_active_actor(d, actor)
            if kind=='shopping' and any(t['kind']=='shopping' and t['status'] in ('OPEN','CLAIMED') and key(t['item'])==key(item) for t in d['tasks'].values()):raise LifeError('此品項已有未完成採買任務，請先查看清單')
            t={'id':uid(),'title':title,'kind':kind,'place':place.strip(),'due':iso(parse_time(due)) if due else '', 'item':item,'quantity':quantity if kind=='shopping' else 0,'unit':unit,'effort':effort,'status':'OPEN','owner':str(actor),'assignee':'','created':iso(now()),'completed':'','revision':0}
            d['tasks'][t['id']]=t;self.log(d,actor,'task_create',t['id']);return t
    def _task(self,d,id):
        t=d['tasks'].get(id)
        if not t:raise LifeError('找不到任務 ID')
        return t
    def list_tasks(self,status='ACTIVE'):
        with self.state() as d: return [t for t in d['tasks'].values() if status=='ALL' or (status=='ACTIVE' and t['status'] in ('OPEN','CLAIMED')) or t['status']==status]
    def transition(self,actor,id,action):
        actor=str(actor)
        with self.state(True) as d:
            self._require_active_actor(d, actor)
            t=self._task(d,id);s=t['status']
            if action=='claim':
                if s=='CLAIMED' and t['assignee']==actor:return t
                if s!='OPEN':raise LifeError('任務已被認領或結束')
                t.update(status='CLAIMED',assignee=actor)
            elif action=='release':
                if s!='CLAIMED' or t['assignee']!=actor:raise LifeError('僅認領者可釋出任務')
                t.update(status='OPEN',assignee='',released_at=iso(now()))
            elif action=='complete':
                if s=='DONE' and t['assignee']==actor:return t
                if s!='CLAIMED' or t['assignee']!=actor:raise LifeError('僅認領者可完成任務')
                if t['kind']=='shopping':self._adjust(d,t['item'],t['quantity'],t['unit'],actor)
                t.update(status='DONE',completed=iso(now()))
            elif action=='cancel':
                if s not in ('OPEN','CLAIMED') or t['owner']!=actor:raise LifeError('僅建立者可取消未完成任務')
                t.update(status='CANCELLED')
            else:raise LifeError('未知操作')
            t['revision']+=1;self.log(d,actor,action,id);return t
    def trip(self,actor,places,until,limit=5):
        if not isinstance(places,list) or not places:raise LifeError('請提供至少一個順路地點')
        ps=[key(p) for p in places];end=parse_time(until)
        if end<=now():raise LifeError('行程結束時間必須在未來')
        with self.state(True) as d:
            self._require_active_actor(d, actor)
            d['trips'][str(actor)]={'places':ps,'until':iso(end)}
            matches=[t for t in d['tasks'].values() if t['status']=='OPEN' and t['place'] and key(t['place']) in ps and (not t['due'] or end<=parse_time(t['due']))]
            return sorted(matches,key=lambda t:(t['due'] or '9999',t['created']))[:max(1,min(limit,10))]
    def availability(self,actor,until,max_effort=3):
        end=parse_time(until)
        if end<=now() or not isinstance(max_effort,int) or not 1<=max_effort<=5:raise LifeError('請提供未來時間及 1–5 工作量')
        with self.state(True) as d:
            self._require_active_actor(d, actor)
            d['availability'][str(actor)]={'until':iso(end),'effort':max_effort}
    def fair_candidates(self,id,members):
        with self.state() as d:
            t=self._task(d,id)
            if t['status']!='OPEN':return []
            result=[];cutoff=now()-timedelta(days=7)
            for u,a in d['availability'].items():
                if u not in members or parse_time(a['until'])<=now() or a['effort']<t['effort']:continue
                if t['due'] and parse_time(t['due'])<now():continue
                active=sum(x['effort'] for x in d['tasks'].values() if x['status']=='CLAIMED' and x['assignee']==u)
                done=sum(x['effort'] for x in d['tasks'].values() if x['status']=='DONE' and x['assignee']==u and parse_time(x['completed'])>=cutoff)
                if active+t['effort']<=a['effort']:result.append({'user_id':u,'active_effort':active,'last_7_days_effort':done,'score':active+done})
            return sorted(result,key=lambda x:(x['score'],x['user_id']))
    def expense(self,actor,title,amount,members,task_id=''):
        total=cents(amount);actor=str(actor);ids=sorted(set(map(str,members)))
        if actor not in ids or not ids:raise LifeError('分攤者須包含付款人')
        with self.state(True) as d:
            self._require_active_actor(d, actor)
            if d.get('family') and not all(d['family']['members'].get(u, {}).get('active', False) for u in ids):
                raise LifeError('分攤對象包含已移除或未登記的成員。')
            if task_id:
                t=self._task(d,task_id)
                if t['status']!='DONE' or t['assignee']!=actor:raise LifeError('只能對本人已完成任務登記支出')
                if any(e['task_id']==task_id and not e.get('voided') for e in d['expenses'].values()):raise LifeError('此任務已登記支出')
            q,r=divmod(total,len(ids)); shares={u:q+(i<r) for i,u in enumerate(ids)}
            e={'id':uid(),'title':text(title),'payer':actor,'cents':total,'shares':shares,'task_id':task_id,'at':iso(now()),'settled':[]}
            d['expenses'][e['id']]=e; self.log(d,actor,'expense',e['id']);return e
    def expenses(self):
        with self.state() as d: return list(d['expenses'].values())
    def balances(self):
        with self.state() as d:
            b={}
            for e in d['expenses'].values():
                if e.get('voided'):continue
                for u,v in e['shares'].items():
                    if u==e['payer'] or u in e['settled']:continue
                    b[u]=b.get(u,0)-v;b[e['payer']]=b.get(e['payer'],0)+v
            return b
    def settle(self,actor,id,debtor):
        with self.state(True) as d:
            self._require_active_actor(d, actor)
            e=d['expenses'].get(id)
            if e and e.get('voided'):raise LifeError('這筆支出已撤銷，不需結清。')
            if not e or e['payer']!=str(actor) or debtor not in e['shares'] or debtor==str(actor):raise LifeError('僅付款者可確認已收到指定分攤款')
            if debtor not in e['settled']:e['settled'].append(debtor);self.log(d,actor,'settle',id)
            return e
    def foods(self,days=3):
        with self.state() as d:return sorted([f for f in d['foods'].values() if f['quantity']>0 and parse_time(f['expires'])<=now()+timedelta(days=days)],key=lambda f:f['expires'])
    def food_rescue(self,days=3):
        # Conservative recipe examples, only from explicitly registered, unexpired batches.
        recipes=[('番茄炒蛋',({'番茄','tomato','tomatoes'},{'雞蛋','egg','eggs'})),('洋蔥炒蛋',({'洋蔥','onion','onions'},{'雞蛋','egg','eggs'})),('香蕉牛奶',({'香蕉','banana','bananas'},{'牛奶','milk'}))]
        with self.state() as d:
            valid=[f for f in d['foods'].values() if f['quantity']>0 and parse_time(f['expires'])>now()]
            expiring=[f for f in valid if parse_time(f['expires'])<=now()+timedelta(days=days)]
            names={key(f['item']) for f in valid};soon={key(f['item']) for f in expiring}
            suggestions=[]
            for title,groups in recipes:
                if all(names & g for g in groups) and any(soon & g for g in groups):suggestions.append(title)
            return {'batches':[dict(f,expired=parse_time(f['expires'])<=now()) for f in d['foods'].values() if f['quantity']>0 and parse_time(f['expires'])<=now()+timedelta(days=days)],'recipe_examples':suggestions,'inventory':{v['item_name']:v for v in d['stock'].values()},'notice':'僅參考已登記食材；請確認實際保存、過敏與份量。已過期請勿食用。'}
    def add_food(self,actor,item,quantity,unit,expires):
        positive(quantity);exp=parse_time(expires)
        if exp<=now():raise LifeError('請勿登記已過期食材')
        with self.state(True) as d:
            self._require_active_actor(d, actor)
            f={'id':uid(),'item':text(item),'quantity':quantity,'unit':unit,'expires':iso(exp),'owner':str(actor)};d['foods'][f['id']]=f;self.log(d,actor,'food_add',f['id']);return f
    def consume_food(self,actor,id,quantity):
        positive(quantity)
        with self.state(True) as d:
            self._require_active_actor(d, actor)
            f=d['foods'].get(id)
            if not f or f['quantity']<quantity:raise LifeError('食材批次不存在或數量不足')
            f['quantity']-=quantity;self.log(d,actor,'food_remove',id);return f
    def threshold(self,item,minimum,place='',unit=''):
        if isinstance(minimum,bool) or not isinstance(minimum,int) or minimum<0:raise LifeError('最低庫存須為非負整數')
        with self.state(True) as d:d['thresholds'][key(item)]={'item':item,'minimum':minimum,'place':place,'unit':unit}
    def reminders(self):
        with self.state() as d:
            out=[];t0=now()
            for t in d['tasks'].values():
                if t['status']=='OPEN' and t.get('released_at'):
                    out.append((f"released:{t['id']}:{t['revision']}",f"任務 {t['id']}：{t['title']} 已釋出，歡迎其他成員接力。"))
                if t['status'] in ('OPEN','CLAIMED') and t['due'] and parse_time(t['due'])<=t0+timedelta(hours=2):out.append((f"due:{t['id']}:{t['revision']}",f"任務 {t['id']}：{t['title']} 即將到期或已逾期（{t['status']}）"))
            for k,v in d['thresholds'].items():
                stock=d['stock'].get(k,{}).get('amount',0)
                if stock<v['minimum'] and not any(t['kind']=='shopping' and key(t['item'])==k and t['status'] in ('OPEN','CLAIMED') for t in d['tasks'].values()):out.append((f'low:{k}:{t0.astimezone(TZ).date()}',f"{v['item']} 庫存 {stock}，低於設定 {v['minimum']}，建議建立採買任務。"))
            for f in d['foods'].values():
                if f['quantity']>0 and parse_time(f['expires'])<=t0+timedelta(days=2):out.append((f"food:{f['id']}:{t0.astimezone(TZ).date()}",f"食材 {f['item']} 批次 {f['id']} 即將到期或已過期；先確認保存狀況，已過期請勿食用。"))
            return [(k,v) for k,v in out if k not in d['reminders']]
    def mark_reminder(self,k):
        with self.state(True) as d:
            d['reminders'][k]=iso(now());d['reminders']={x:v for x,v in d['reminders'].items() if parse_time(v)>now()-timedelta(days=30)}

    # Management shares the existing transaction and database with life data.
    def family_snapshot(self):
        with self.state() as state:
            return state.get('family')

    def initialize_family(self, guild_id, members, channel_id=None, reminder_channel_id=None):
        guild_id = str(int(guild_id))
        with self.state(True) as state:
            if state.get('family') is not None:
                self._family(state, guild_id)
                return state['family']
            imported = {}
            for member in members:
                member_id = str(int(member['id']))
                if member_id in imported:
                    continue
                alias = str(member.get('alias') or member.get('role') or member.get('display_name') or member['name'])
                imported[member_id] = {
                    **member, 'id': member_id, 'alias': alias, 'active': True,
                }
            family = {
                'guild_id': guild_id, 'members': imported, 'revision': 0,
                'chat_channel_id': str(channel_id) if channel_id else None,
                'reminders': {
                    'enabled': bool(reminder_channel_id),
                    'channel_id': str(reminder_channel_id) if reminder_channel_id else None,
                    'quiet_start': '', 'quiet_end': '', 'timezone': 'Asia/Taipei',
                },
                'history': [],
            }
            state['family'] = family
            self._family_log(family, 'system', 'family.import', {'members': len(imported)})
            return family

    def _family(self, state, guild_id, expected_revision=None):
        family = state.get('family')
        if family is None or family['guild_id'] != str(guild_id):
            raise LifeError('此伺服器無法存取這份家庭資料。')
        if expected_revision is not None and family['revision'] != expected_revision:
            raise LifeError('設定已被其他操作更新，請重新執行指令並確認。')
        return family

    @staticmethod
    def _family_log(family, actor, action, details):
        family['revision'] += 1
        family['history'].append({
            'at': iso(now()), 'actor': str(actor), 'action': action,
            'details': details, 'revision': family['revision'],
        })

    @staticmethod
    def _check_alias(family, member_id, alias):
        alias = text(alias, '成員稱呼', 80)
        for other_id, member in family['members'].items():
            if other_id != str(member_id) and member['active'] and member['alias'].casefold() == alias.casefold():
                raise LifeError('這個稱呼已由另一位成員使用，請選擇不同稱呼。')
        return alias

    def setup_family(self, guild_id, actor, member, channel_id, expected_revision=None):
        member_id = str(member['id'])
        if str(actor) != member_id:
            raise LifeError('初始化只能登記操作者本人。')
        with self.state(True) as state:
            family = self._family(state, guild_id, expected_revision)
            existing = family['members'].get(member_id)
            if not existing or not existing['active']:
                alias = self._check_alias(family, member_id, member['alias'])
                family['members'][member_id] = {
                    **member, 'id': member_id, 'alias': alias, 'active': True,
                    'joined_time': (existing or {}).get('joined_time') or iso(now()),
                }
                self._family_log(family, actor, 'family.add', {'id': member_id, 'alias': alias})
            channel_id = str(int(channel_id))
            if family['chat_channel_id'] != channel_id:
                old = family['chat_channel_id']
                family['chat_channel_id'] = channel_id
                self._family_log(family, actor, 'family.setup', {'before': old, 'after': channel_id})
            return family

    def add_family_member(self, guild_id, actor, member):
        with self.state(True) as state:
            family = self._family(state, guild_id)
            member_id = str(member['id'])
            alias = self._check_alias(family, member_id, member['alias'])
            existing = family['members'].get(member_id)
            if existing and existing['active']:
                raise LifeError('這位成員已登記，修改稱呼請使用 /family rename。')
            family['members'][member_id] = {
                **member, 'id': member_id, 'alias': alias, 'active': True,
                'joined_time': (existing or {}).get('joined_time') or iso(now()),
            }
            self._family_log(family, actor, 'family.add', {'id': member_id, 'alias': alias})
            return family

    def rename_family_member(self, guild_id, actor, member_id, alias):
        with self.state(True) as state:
            family = self._family(state, guild_id)
            member_id = str(member_id)
            member = family['members'].get(member_id)
            if not member or not member['active']:
                raise LifeError('這位使用者尚未登記為有效成員。')
            alias = self._check_alias(family, member_id, alias)
            if member['alias'] != alias:
                before = member['alias']
                member['alias'] = alias
                self._family_log(family, actor, 'family.rename', {'id': member_id, 'before': before, 'after': alias})
            return family

    @staticmethod
    def _removal_blockers(state, member_id):
        tasks = [task['id'] for task in state['tasks'].values()
                 if task['status'] == 'CLAIMED' and task['assignee'] == member_id]
        expenses = []
        for expense in state['expenses'].values():
            if expense.get('voided'):
                continue
            unpaid = [debtor for debtor, share in expense['shares'].items()
                      if share > 0 and debtor != expense['payer'] and debtor not in expense['settled']]
            if unpaid and (expense['payer'] == member_id or member_id in unpaid):
                expenses.append(expense['id'])
        return {'tasks': tasks, 'expenses': expenses}

    def member_removal_blockers(self, member_id):
        with self.state() as state:
            return self._removal_blockers(state, str(member_id))

    def remove_family_member(self, guild_id, actor, member_id, expected_revision=None):
        member_id = str(member_id)
        with self.state(True) as state:
            family = self._family(state, guild_id, expected_revision)
            member = family['members'].get(member_id)
            if not member or not member['active']:
                raise LifeError('這位使用者已經沒有使用資格。')
            blockers = self._removal_blockers(state, member_id)
            if blockers['tasks'] or blockers['expenses']:
                raise LifeError('請先釋出或完成認領中的任務，並結清涉及此成員的款項。')
            member['active'] = False
            self._family_log(family, actor, 'family.remove', {'id': member_id, 'alias': member['alias']})
            return family

    def change_family_channel(self, guild_id, actor, channel_id, expected_revision=None):
        with self.state(True) as state:
            family = self._family(state, guild_id, expected_revision)
            channel_id = str(int(channel_id))
            if family['chat_channel_id'] != channel_id:
                before = family['chat_channel_id']
                family['chat_channel_id'] = channel_id
                self._family_log(family, actor, 'family.channel', {'before': before, 'after': channel_id})
            return family

    @staticmethod
    def validate_quiet_hours(start, end):
        if not start and not end:
            return
        for value in (start, end):
            if not isinstance(value, str) or len(value) != 5:
                raise LifeError('安靜時段請同時提供 HH:MM 起訖，或將兩者填 off 清除。')
            try:
                datetime.strptime(value, '%H:%M')
            except ValueError:
                raise LifeError('安靜時段格式必須為 HH:MM。')
        if start == end:
            raise LifeError('安靜時段起訖不可相同。')

    def configure_reminders(self, guild_id, actor, changes, expected_revision=None):
        if not set(changes) <= {'enabled', 'channel_id', 'quiet_start', 'quiet_end'}:
            raise LifeError('未知的提醒設定。')
        with self.state(True) as state:
            family = self._family(state, guild_id, expected_revision)
            before = family['reminders'].copy()
            updated = {**before, **changes}
            if not isinstance(updated['enabled'], bool):
                raise LifeError('提醒開關必須為布林值。')
            if updated['channel_id'] is not None:
                updated['channel_id'] = str(int(updated['channel_id']))
            if updated['enabled'] and not updated['channel_id']:
                raise LifeError('開啟提醒前請先指定提醒頻道。')
            self.validate_quiet_hours(updated['quiet_start'], updated['quiet_end'])
            if updated != before:
                family['reminders'] = updated
                self._family_log(family, actor, 'family.reminders', {'before': before, 'after': updated})
            return family

    def reminder_delivery_settings(self, at=None):
        family = self.family_snapshot()
        if family is None:
            return None
        settings = family['reminders']
        if not settings['enabled'] or not settings['channel_id']:
            return None
        start, end = settings['quiet_start'], settings['quiet_end']
        if start and end:
            clock = (at or now()).astimezone(TZ).strftime('%H:%M')
            quiet = start <= clock < end if start < end else clock >= start or clock < end
            if quiet:
                return None
        return {'guild_id': family['guild_id'], **settings}

    def dashboard(self, member_id):
        member_id = str(member_id)
        with self.state() as state:
            self._require_active_actor(state, member_id)
            low_stock = []
            for item_key, threshold in state['thresholds'].items():
                amount = state['stock'].get(item_key, {}).get('amount', 0)
                if amount < threshold['minimum']:
                    low_stock.append({**threshold, 'amount': amount})
            receivable = payable = 0
            for expense in state['expenses'].values():
                if expense.get('voided'):
                    continue
                for debtor, share in expense['shares'].items():
                    if debtor == expense['payer'] or debtor in expense['settled']:
                        continue
                    if expense['payer'] == member_id:
                        receivable += share
                    elif debtor == member_id:
                        payable += share
            return {
                'open_tasks': [t for t in state['tasks'].values() if t['status'] == 'OPEN'],
                'my_tasks': [t for t in state['tasks'].values() if t['status'] == 'CLAIMED' and t['assignee'] == member_id],
                'low_stock': low_stock,
                'foods': sorted([f for f in state['foods'].values() if f['quantity'] > 0 and parse_time(f['expires']) <= now() + timedelta(days=3)], key=lambda f: f['expires']),
                'receivable': receivable, 'payable': payable,
            }

    @staticmethod
    def _require_active_actor(state, actor):
        family = state.get('family')
        if family is not None and not family['members'].get(str(actor), {}).get('active', False):
            raise LifeError('僅已登記的有效共同生活成員可以使用。')

    def storage_health(self):
        with sqlite3.connect(self.path, timeout=5) as connection:
            healthy = connection.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
            connection.execute('BEGIN IMMEDIATE')
            connection.execute('UPDATE household SET data=data WHERE id=1')
            connection.rollback()
            return healthy

