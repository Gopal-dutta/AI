"""The X2 provenance exception must never permit engine access."""
if __name__=='__main__':
    from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__,__name__)
import tempfile,unittest,sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import policy_isolation as PI

class Boundary(unittest.TestCase):
    def check_source(self,text,path='backend/rag/unapproved.py'):
        with tempfile.TemporaryDirectory(prefix='x2_boundary_') as temp:
            root=Path(temp);file=root/path;file.parent.mkdir(parents=True);file.write_text(text,encoding='utf-8')
            with patch.object(PI,'_ROOT',str(root)):return PI.violations()
    def test_exact_provenance_literal_is_allowed(self):
        self.assertEqual(self.check_source("p={'source':'selected_policy_engine'}\n"),[])
    def test_unapproved_import_is_rejected_even_beside_literal(self):
        self.assertTrue(self.check_source("p={'source':'selected_policy_engine'}\nfrom backend.policy_engine import adapter\n"))
    def test_identifiers_comments_and_other_literals_stay_protected(self):
        for text in ('selected_policy_engine = None\n','# policy_engine access\n',"p='other_policy_engine'\n"):
            with self.subTest(text=text):self.assertTrue(self.check_source(text))
    def test_dynamic_engine_reference_remains_rejected(self):
        self.assertTrue(self.check_source("import importlib\nimportlib.import_module('backend.policy_engine.adapter')\n"))
    def test_allowed_module_still_cannot_import_unapproved_name(self):
        self.assertTrue(self.check_source('from backend.policy_engine import mapping\n','backend/rag/repo_fill.py'))
    def test_direct_engine_submodule_still_rejected(self):
        self.assertTrue(self.check_source('from backend.policy_engine.mapping import classify\n','backend/rag/repo_fill.py'))
    def test_existing_allowed_import_remains_accepted(self):
        self.assertEqual(self.check_source('from backend.policy_engine import adapter\n','backend/rag/repo_fill.py'),[])
    def test_exception_is_literal_exact(self):
        self.assertTrue(self.check_source("p='selected_policy_engine_extra'\n"))

if __name__=='__main__':unittest.main()
