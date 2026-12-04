import unittest
from copy import deepcopy
from promote_updates import promote

def package(v, h):
    return {"id":"test.app","title":"Test","manifest":{"id":"test.app","version":v,"type":"web","rootRequired":False,"sourceUrl":"https://github.com/example/app","ipkUrl":"https://github.com/example/app/releases/download/v"+v+"/test.ipk","ipkHash":{"sha256":h*64}}}

class PromotionTests(unittest.TestCase):
    def setUp(self):
        self.base={"packages":[package("1.0.0","a")]}
        self.c={"packages":[package("1.0.1","b")]}
        self.r={"verified":[{"id":"test.app","version":"1.0.1","sha256":"b"*64,"kind":"update","bytes":100}]}
    def test_update(self):
        self.assertEqual(promote(self.base,self.c,self.r)["packages"][0]["manifest"]["version"],"1.0.1")
        self.assertEqual(self.base["packages"][0]["manifest"]["version"],"1.0.0")
    def test_missing_evidence(self):
        self.assertEqual(promote(self.base,self.c,{"verified":[]}),self.base)
    def test_root(self):
        self.c["packages"][0]["manifest"]["rootRequired"]=True
        self.assertEqual(promote(self.base,self.c,self.r),self.base)
    def test_origin(self):
        self.c["packages"][0]["manifest"]["sourceUrl"]="https://github.com/other/app"
        self.assertEqual(promote(self.base,self.c,self.r),self.base)
    def test_downgrade(self):
        self.c["packages"][0]["manifest"]["version"]="0.9.0"
        self.assertEqual(promote(self.base,self.c,self.r),self.base)
    def test_requirements(self):
        self.c["packages"][0]["requirements"]={"webosRelease":">=26"}
        self.assertEqual(promote(self.base,self.c,self.r),self.base)
    def test_new(self):
        self.c["packages"][0]["id"]="other.app"
        self.assertEqual(promote(self.base,self.c,self.r),self.base)

if __name__=="__main__":
    unittest.main()
