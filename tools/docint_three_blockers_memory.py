"""In-memory synthetic tests: no disposable workspace or source/data mutations."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import importlib.abc, importlib.util, os, unittest
ROOT=Path(__file__).resolve().parents[1]
AUDIT=Path('D:/ClaimBrain_review/docint_1abc_final_three_blockers_20261127')
sys.path.insert(0,str(ROOT))
os.environ['AKG_VALIDATION_PROTECTED_ROOT']=str(ROOT)
os.environ['AKG_VALIDATION_SAFETY_LOG']=str(AUDIT/(sys.argv[1]+'_memory.safety.log'))
sys.path.insert(0,str(ROOT/'tools/offline_bootstrap'))
import sitecustomize
if sys.argv[1]=='before':
    class Frozen(importlib.abc.MetaPathFinder):
        def find_spec(self,fullname,path=None,target=None):
            source=AUDIT/'before_source'/Path(*fullname.split('.')).with_suffix('.py')
            if source.is_file(): return importlib.util.spec_from_file_location(fullname,source)
    sys.meta_path.insert(0,Frozen())
from tools.test_docint_three_blockers import ThreeBlockers
with (AUDIT/(sys.argv[1]+'_focused.log')).open('w',encoding='utf-8') as stream:
    result=unittest.TextTestRunner(stream=stream,verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ThreeBlockers))
print('tests',result.testsRun,'failures',len(result.failures),'errors',len(result.errors))
