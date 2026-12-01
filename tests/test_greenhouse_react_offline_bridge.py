"""Greenhouse offline bridge schema checks. No employer requests in unit tests."""
import unittest
from app.greenhouse_react_offline_bridge import plan

def field(id,label,type='text',required=False,index=0):
    return {'id':id,'name':'','label':label,'type':type,'autocomplete':'',
            'required':required,'visible':True,'index':index}

class ReactOfflineBridgeTests(unittest.TestCase):
    def base(self):
        return [
            field('first_name','First Name *',required=True,index=0),
            field('last_name','Last Name *',required=True,index=1),
            field('email','Email *',required=True,index=2),
            field('resume','Resume',type='file',index=3),
            field('country','Country',index=4),
            field('iti-0__search-input','Search',type='search',index=5)]
    def test_known_live_fields_are_distinct(self):
        result=plan(self.base())
        self.assertEqual(set(result['mapped']),{'first_name','last_name','email','resume'})
        self.assertEqual(result['auxiliary'],['iti-0__search-input'])
    def test_sensitive_optional_fields_are_not_filled(self):
        result=plan(self.base()+[field('gender','Gender',index=6)])
        self.assertEqual(result['sensitive'],['gender'])
    def test_duplicate_identity_field_fails_closed(self):
        with self.assertRaisesRegex(ValueError,'Duplicate'):
            plan(self.base()+[field('email','Email',index=7)])
    def test_unmapped_required_question_fails_closed(self):
        with self.assertRaisesRegex(ValueError,'Unmapped'):
            plan(self.base()+[field('custom_123','Describe work authorization',required=True,index=8)])
    def test_missing_resume_fails_closed(self):
        with self.assertRaisesRegex(ValueError,'Missing'):
            plan([f for f in self.base() if f['id']!='resume'])
if __name__=='__main__':unittest.main()
