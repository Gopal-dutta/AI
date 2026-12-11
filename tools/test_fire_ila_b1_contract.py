"""Mutation tests for the separately reconciled B1 contract; no provider/OCR."""
if __name__=='__main__':
    from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__,__name__)
import ast,hashlib,json,sys,tempfile,types,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools import _report_quality_fixture as FX
TMP=tempfile.TemporaryDirectory();FX.offline(TMP.name)
from backend.rag import repo_narrative as RN
ns={'_h':lambda s:hashlib.sha256(s.encode()).hexdigest()}
tree=ast.parse((ROOT/'tools/test_bajaj_fire_fsr.py').read_text(encoding='utf-8'))
nodes=[n for n in tree.body if (isinstance(n,ast.FunctionDef) and n.name.startswith('_b1_')) or
 (isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id.startswith('_B1_') for t in n.targets))]
exec(compile(ast.Module(body=nodes,type_ignores=[]),'B1 contract helpers','exec'),ns)
gold=json.loads((ROOT/'tools/fixtures/bajaj_fire_fsr/ila_prompt_golden.json').read_text())
class B1Contract(unittest.TestCase):
    def test_exact_approved_ila_passes(self):self.assertEqual(ns['_b1_ila_mismatches'](RN,gold),[])
    def test_exact_original_fsr_passes(self):self.assertEqual(ns['_b1_fsr_mismatches'](RN),[])
    def test_every_fsr_prompt_mutation_is_rejected(self):
        for name in ns['_B1_FSR_PROMPTS']:
            with self.subTest(prompt=name):
                original=getattr(RN,name)
                with patch.object(RN,name,side_effect=lambda *a,_f=original,**k:_f(*a,**k)+' Unauthorized FSR modification.'):
                    self.assertIn(name,ns['_b1_fsr_mismatches'](RN))
    def test_every_ila_prompt_mutation_is_rejected(self):
        for name in gold['prompts']:
            with self.subTest(prompt=name):
                original=getattr(RN,name)
                with patch.object(RN,name,side_effect=lambda *a,_f=original,**k:_f(*a,**k)+' Unauthorized ILA modification.'):
                    self.assertIn(name,ns['_b1_ila_mismatches'](RN,gold))
    def test_removing_approved_guidance_is_rejected(self):
        original=RN._p_fire_circumstances
        with patch.object(RN,'_p_fire_circumstances',side_effect=lambda *a,**k:original(*a,**k).replace('- FIRE ILA DETAIL GUIDE:','- ALTERED GUIDE:',1)):
            self.assertIn('_p_fire_circumstances',ns['_b1_ila_mismatches'](RN,gold))
if __name__=='__main__':unittest.main()
