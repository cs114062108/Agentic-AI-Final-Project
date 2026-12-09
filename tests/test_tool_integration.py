"""Exercise original Toolbox/ToolCog/schema generator with offline service stand-ins."""
import os, subprocess, sys
from pathlib import Path

def test_toolbox_integration(tmp_path):
    script = r'''
import json, logging, sys, types
from pathlib import Path
from src.life_store import LifeStore
from datetime import timedelta
from src.life_store import now, iso
from importlib import import_module
# Only external service imports are stubbed; project registration and processing are real.
def mod(name,**attrs):
    m=types.ModuleType(name);m.__dict__.update(attrs);sys.modules[name]=m;return m
mod('openai',__path__=[]);mod('openai.types',__path__=[],FunctionDefinition=dict);mod('openai.types.chat',ChatCompletionToolUnionParam=dict)
u=mod('src.utils',__path__=[str(Path('src/utils').resolve())],Logger=logging.getLogger('offline'),RESULTS_DIR=Path(sys.argv[1]))
u.ToolType=import_module('src.utils.definition').ToolType
store=LifeStore(Path(sys.argv[1])/'integration.sqlite3')
class Family:
    life_store=store
    family_member_ids=[1,2]
    family_member_datas=[{'id':1,'display_name':'A'},{'id':2,'display_name':'B'}]
    notes=[]
    @property
    def grocery_dict(self):return store.inventory()[0]
    def add_or_use_item(self,item_name,amount,user_name='',unit=''):
        return True,store.adjust_stock(item_name,amount,unit,user_name)
    def delete_item(self,item_name,user_name=''):return store.delete_stock(item_name,user_name)
mod('src.core.services',family_manager=Family())
from src.agent.agent_toolbox import Toolbox
box=Toolbox(tools=[])
assert {'read_all_groceries','record_groceries','delete_grocery_item','get_current_weather','life_create_task','life_sidequest','life_task_action','life_fairshare','life_expense','life_food_rescue'}<=set(box.tool_names),box.tool_names
assert len(box.tool_names)==len(set(box.tool_names))
for schema in box.tool_schemas:
    if schema['function']['name'].startswith('life_'):assert 'user_id' not in schema['function']['parameters']['properties']
def call(name,actor,**args):
    ok,out=box.process_tool(name,json.dumps(args),prefills={'user_id':str(actor),'user_name':str(actor)})
    assert ok,out
    return json.loads(out)
assert not call('life_list_tasks',999)['ok']
t=call('life_create_task',1,title='買雞蛋',kind='shopping',item='雞蛋',quantity=2,unit='盒',place='全聯')['data']
assert call('life_sidequest',2,places=['全聯'],until=iso(now()+timedelta(hours=1)))['data'][0]['id']==t['id']
assert call('life_task_action',2,task_id=t['id'],action='claim')['ok']
assert not call('life_task_action',1,task_id=t['id'],action='complete')['ok']
assert call('life_task_action',2,task_id=t['id'],action='complete')['ok']
assert store.inventory()[0]['雞蛋']['amount']==2
assert call('life_expense',2,title='雞蛋',amount=100,member_ids=['1','2'],task_id=t['id'])['ok']
assert not call('life_expense',2,title='invalid',amount=100,member_ids=['2','3'])['ok']
box.save_tool_schemas()
'''
    root=Path(__file__).resolve().parents[1]
    result=subprocess.run([sys.executable,'-c',script,str(tmp_path)],cwd=root,capture_output=True,text=True)
    assert result.returncode==0,result.stdout+result.stderr
    # Optional export, used for updating the repository's existing schema snapshot.
    if os.getenv('EXPORT_TOOL_SCHEMAS')=='1':
        (root/'results/tool_schemas.json').write_bytes((tmp_path/'tool_schemas.json').read_bytes())
