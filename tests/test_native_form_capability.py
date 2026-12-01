import unittest
from app.native_form_capability import analyze
URL='https://job-boards.greenhouse.io/example/jobs/123'

class TransportTests(unittest.TestCase):
    def test_js_get_form_rejected(self):
        result=analyze(URL,200,{},b'<form id="application-form" class="application--form"><button type="submit">Submit</button></form>')
        self.assertEqual(result['declared_method'],'get')
        self.assertFalse(result['native_post_supported'])
        self.assertEqual(result['classification'],'not_a_supported_native_post')
    def test_safe_native_post_candidate_only(self):
        result=analyze(URL,200,{},b'<form id="application_form" method="POST" action="/example/apply"><input type="email" required></form>')
        self.assertTrue(result['native_post_supported'])
        self.assertEqual(result['classification'],'static_native_post_candidate')
    def test_cross_origin_post_rejected(self):
        r=analyze(URL,200,{},b'<form id="application_form" method="post" action="https://other.example/apply"></form>')
        self.assertFalse(r['native_post_supported'])
    def test_redirect_not_followed_and_no_form(self):
        r=analyze(URL,302,{'location':'https://example.com'},b'')
        self.assertEqual(r['classification'],'redirect_requires_manual_review')
        self.assertFalse(r['native_post_supported'])
        r=analyze(URL,200,{},b'<html>No forms</html>')
        self.assertFalse(r['native_post_supported'])

if __name__=='__main__':unittest.main()
