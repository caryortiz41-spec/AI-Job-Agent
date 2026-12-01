"""Required-field triage may emit counts, never application answers or labels."""
import unittest
from datetime import datetime,timezone
from app.application_browser.greenhouse_js_preflight import unmapped_required_summary
from app.form_handoff_summary import summarize

class RequiredFieldSummaryTests(unittest.TestCase):
    def test_counts_unmapped_required_without_leaking_field_names(self):
        fields=[{'id':'email','label':'Email','type':'email','required':True},
                {'id':'custom_123','label':'Private sensitive employer question','type':'text','required':True},
                {'id':'custom_456','label':'Another unknown question','type':'select-one','required':True},
                {'id':'custom_optional','label':'Optional private question','required':False}]
        result=unmapped_required_summary(fields)
        self.assertEqual(result,{'unmapped_required_count':2,'unmapped_required_visible_count':0,'unmapped_required_identified_count':2,'unmapped_required_anonymous_count':0,'unmapped_required_select_widget_internal_count':0,'identified_custom_selection_count':0,'identified_multiline_answer_count':0,'identified_other_control_count':2,'unmapped_required_controls_by_type':{'selection_controls':1,'text_controls':1,'file_controls':0,'other_controls':0}})
        self.assertNotIn('Private',str(result))
        self.assertNotIn('custom_123',str(result))
    def test_anonymous_controls_are_counted_not_silently_deduplicated(self):
        fields=[{'id':'question_123','name':'','label':'Question 1','type':'text','required':True,'visible':True},
                {'id':'','name':'','label':'','type':'text','required':True,'visible':True},
                {'id':'','name':'','label':'','type':'text','required':True,'visible':True}]
        report=unmapped_required_summary(fields)
        self.assertEqual(report['unmapped_required_count'],3)
        self.assertEqual(report['unmapped_required_identified_count'],1)
        self.assertEqual(report['unmapped_required_anonymous_count'],2)
        self.assertEqual(report['unmapped_required_visible_count'],3)
        self.assertEqual(report['unmapped_required_select_widget_internal_count'],0)
        self.assertNotIn('question_123',str(report))

    def test_custom_selection_and_multiline_are_distinct_manual_controls(self):
        fields=[{'id':'question_11','name':'','required':True,'type':'text','dom_role':'combobox'},
                {'id':'question_12','name':'','required':True,'type':'text','dom_role':'combobox'},
                {'id':'question_13','name':'','required':True,'type':'textarea','dom_role':''},
                {'id':'','name':'','required':True,'type':'text','select_shell_internal':True}]
        result=unmapped_required_summary(fields)
        self.assertEqual(result['unmapped_required_count'],4)
        self.assertEqual(result['identified_custom_selection_count'],2)
        self.assertEqual(result['identified_multiline_answer_count'],1)
        self.assertEqual(result['identified_other_control_count'],0)
        self.assertEqual(result['unmapped_required_select_widget_internal_count'],1)
        self.assertNotIn('question_11',str(result))

    def test_select_shell_internal_is_still_a_required_blocker(self):
        fields=[{'id':'question_99','name':'','type':'text','required':True},
                {'id':'','name':'','type':'text','required':True,'select_shell_internal':True},
                {'id':'','name':'','type':'text','required':True,'select_shell_internal':True}]
        result=unmapped_required_summary(fields)
        self.assertEqual(result['unmapped_required_count'],3)
        self.assertEqual(result['unmapped_required_select_widget_internal_count'],2)
        self.assertNotIn('question_99',str(result))

    def test_handoff_only_reports_count_never_implies_approval(self):
        result=summarize({'generated_at':datetime.now(timezone.utc).isoformat(),
            'rows':[{'job_id':42,'company':'Example','title':'IT Role',
                     'form_reason':'UNMAPPED_REQUIRED_FIELDS',
                     'unmapped_required_count':3,
                     'unmapped_required_identified_count':1,'unmapped_required_anonymous_count':2,
                     'unmapped_required_select_widget_internal_count':2,
                     'identified_custom_selection_count':1,
                     'identified_multiline_answer_count':0,
                     'identified_other_control_count':0,
                     'unmapped_required_controls_by_type':{'selection_controls':2,'text_controls':1,'file_controls':0,'other_controls':0},
                     'form_supported':False,
                     'preliminary_screen_passed':False}]})
        self.assertEqual(result['rows'][0]['unmapped_required_count'],3)
        self.assertIn('3 required form control(s)',result['rows'][0]['instruction'])
        self.assertIn('2 selection, 1 text',result['rows'][0]['instruction'])
        self.assertIn('1 control(s) have identifiers',result['rows'][0]['instruction'])
        self.assertIn('2 are anonymous',result['rows'][0]['instruction'])
        self.assertIn('2 anonymous control(s) appear inside',result['rows'][0]['instruction'])
        self.assertIn('1 custom selection questions, 0 multiline answer fields',result['rows'][0]['instruction'])
        self.assertFalse(result['rows'][0]['form_supported'])
        self.assertFalse(result['rows'][0]['preliminary_screen_passed'])
    def test_untrusted_counts_cannot_be_exposed_as_valid(self):
        for count in ('1',-1,101,True,None):
            with self.subTest(count=count):
                result=summarize({'generated_at':datetime.now(timezone.utc).isoformat(),
                    'rows':[{'job_id':1,'form_reason':'UNMAPPED_REQUIRED_FIELDS','unmapped_required_count':count}]})
                self.assertNotIn(f'Review {count} required form control(s)',result['rows'][0]['instruction'])

if __name__=='__main__':unittest.main()
