"""Single-household durable shared-life state. No Discord or LLM dependency.
All mutations are serialized SQLite transactions; external notifications are separate.
"""
from __future__ import annotations
import json, sqlite3, os, uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from decimal import Decimal, InvalidOperation

TZ = timezone(timedelta(hours=8))
class LifeError(ValueError): pass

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

class LifeStore:
    def __init__(self,path): self.path=Path(path)
    @contextmanager
    def state(self,write=False):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        c=sqlite3.connect(self.path,timeout=15)
        try:
            c.execute('CREATE TABLE IF NOT EXISTS household (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)')
            c.commit(); c.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            row=c.execute('SELECT data FROM household WHERE id=1').fetchone()
            d=json.loads(row[0]) if row else {'stock':{},'stock_version':0,'seeded':False,'tasks':{},'trips':{},'availability':{},'expenses':{},'foods':{},'thresholds':{},'reminders':{},'audit':[]}
            if write:
                yield d
                c.execute('INSERT INTO household VALUES(1,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data',(json.dumps(d,ensure_ascii=False),))
                c.commit()
            else: yield d
        except BaseException:
            c.rollback(); raise
        finally: c.close()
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
            d['trips'][str(actor)]={'places':ps,'until':iso(end)}
            matches=[t for t in d['tasks'].values() if t['status']=='OPEN' and t['place'] and key(t['place']) in ps and (not t['due'] or end<=parse_time(t['due']))]
            return sorted(matches,key=lambda t:(t['due'] or '9999',t['created']))[:max(1,min(limit,10))]
    def availability(self,actor,until,max_effort=3):
        end=parse_time(until)
        if end<=now() or not isinstance(max_effort,int) or not 1<=max_effort<=5:raise LifeError('請提供未來時間及 1–5 工作量')
        with self.state(True) as d:d['availability'][str(actor)]={'until':iso(end),'effort':max_effort}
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
            if task_id:
                t=self._task(d,task_id)
                if t['status']!='DONE' or t['assignee']!=actor:raise LifeError('只能對本人已完成任務登記支出')
                if any(e['task_id']==task_id for e in d['expenses'].values()):raise LifeError('此任務已登記支出')
            q,r=divmod(total,len(ids)); shares={u:q+(i<r) for i,u in enumerate(ids)}
            e={'id':uid(),'title':text(title),'payer':actor,'cents':total,'shares':shares,'task_id':task_id,'at':iso(now()),'settled':[]}
            d['expenses'][e['id']]=e; self.log(d,actor,'expense',e['id']);return e
    def expenses(self):
        with self.state() as d: return list(d['expenses'].values())
    def balances(self):
        with self.state() as d:
            b={}
            for e in d['expenses'].values():
                for u,v in e['shares'].items():
                    if u==e['payer'] or u in e['settled']:continue
                    b[u]=b.get(u,0)-v;b[e['payer']]=b.get(e['payer'],0)+v
            return b
    def settle(self,actor,id,debtor):
        with self.state(True) as d:
            e=d['expenses'].get(id)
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
            f={'id':uid(),'item':text(item),'quantity':quantity,'unit':unit,'expires':iso(exp),'owner':str(actor)};d['foods'][f['id']]=f;self.log(d,actor,'food_add',f['id']);return f
    def consume_food(self,actor,id,quantity):
        positive(quantity)
        with self.state(True) as d:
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
