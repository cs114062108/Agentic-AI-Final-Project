from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
import pytest
from src.life_store import LifeStore, LifeError, now, iso

def future(hours=4):return iso(now()+timedelta(hours=hours))
@pytest.fixture
def db(tmp_path):return LifeStore(tmp_path/'life.sqlite3')
def test_migration_and_inventory(db):
    assert db.seed_stock([{'item_name':'Milk','amount':2,'unit':'瓶','last_recorded_by':'old'}])
    assert not db.seed_stock([])
    assert db.adjust_stock('milk',-1,'瓶','A')==1
    with pytest.raises(LifeError):db.adjust_stock('milk',-2,'瓶','A')
    with pytest.raises(LifeError):db.adjust_stock('milk',1,'盒','A')
    assert db.inventory()[0]['Milk']['amount']==1
    assert LifeStore(db.path).inventory()[0]['Milk']['amount']==1

def shopping(db):return db.create_task('A','買雞蛋','shopping','全聯',future(), '雞蛋',2,'盒')
def test_shopping_idempotency(db):
    t=shopping(db)
    with pytest.raises(LifeError):shopping(db)
    db.transition('B',t['id'],'claim')
    with pytest.raises(LifeError):db.transition('C',t['id'],'complete')
    db.transition('B',t['id'],'complete');db.transition('B',t['id'],'complete')
    assert db.inventory()[0]['雞蛋']['amount']==2
    assert db.list_tasks('DONE')[0]['id']==t['id']

def test_concurrent_claim(db):
    t=shopping(db)
    def claim(u):
        try:db.transition(u,t['id'],'claim');return True
        except LifeError:return False
    with ThreadPoolExecutor(max_workers=2) as ex:assert sum(ex.map(claim,['B','C']))==1

def test_release_and_rescue(db):
    t=shopping(db);db.transition('B',t['id'],'claim')
    assert db.trip('C',['全聯'],future(1))==[]
    db.transition('B',t['id'],'release')
    assert db.trip('C',['全聯'],future(1))[0]['id']==t['id']
    assert db.trip('C',['便利商店'],future(1))==[]
    assert db.trip('C',['全聯'],future(5))==[]

def test_rollback(db):
    t=shopping(db);db.adjust_stock('雞蛋',1,'顆');db.transition('B',t['id'],'claim')
    with pytest.raises(LifeError):db.transition('B',t['id'],'complete')
    assert db.inventory()[0]['雞蛋']['amount']==1
    assert db.list_tasks('CLAIMED')[0]['id']==t['id']

def test_fairness(db):
    t=db.create_task('A','掃地',effort=2);db.availability('B',future(),3);db.availability('C',future(),4)
    prev=db.create_task('A','倒垃圾',effort=1);db.transition('B',prev['id'],'claim');db.transition('B',prev['id'],'complete')
    assert [x['user_id'] for x in db.fair_candidates(t['id'],{'B','C'})]==['C','B']
    assert db.fair_candidates(t['id'],{'D'})==[]

def test_expense(db):
    t=shopping(db);db.transition('A',t['id'],'claim');db.transition('A',t['id'],'complete')
    e=db.expense('A','雞蛋','100.01',['A','B','C'],t['id']);assert sum(e['shares'].values())==10001
    assert sum(db.balances().values())==0
    with pytest.raises(LifeError):db.expense('A','duplicate',100,['A','B'],t['id'])
    with pytest.raises(LifeError):db.settle('B',e['id'],'C')
    db.settle('A',e['id'],'B');db.settle('A',e['id'],'B');assert db.balances().get('B',0)==0

def test_food(db):
    f=db.add_food('A','番茄',3,'顆',future(24));assert db.foods(2)[0]['id']==f['id']
    with pytest.raises(LifeError):db.consume_food('B',f['id'],4)
    assert db.consume_food('B',f['id'],2)['quantity']==1
    with pytest.raises(LifeError):db.add_food('A','expired',1,'',future(-1))

def test_reminder(db):
    db.threshold('衛生紙',2);t=db.create_task('A','倒垃圾',due=future(1))
    alerts=db.reminders();assert len(alerts)==2
    for k,_ in alerts:db.mark_reminder(k)
    assert db.reminders()==[]
    db.transition('A',t['id'],'claim');assert len(db.reminders())==1

def test_permissions(db):
    t=shopping(db)
    with pytest.raises(LifeError):db.transition('B',t['id'],'cancel')
    db.transition('B',t['id'],'claim')
    with pytest.raises(LifeError):db.transition('C',t['id'],'release')
    db.transition('A',t['id'],'cancel');assert db.list_tasks('ACTIVE')==[]

def test_food_recipe_and_released_notice(db):
    db.add_food('A','番茄',2,'顆',future(24));db.add_food('A','雞蛋',2,'顆',future(48))
    assert '番茄炒蛋' in db.food_rescue(3)['recipe_examples']
    t=db.create_task('A','領包裹','errand','櫃台');db.transition('B',t['id'],'claim');db.transition('B',t['id'],'release')
    assert any(k.startswith('released:') for k,_ in db.reminders())
