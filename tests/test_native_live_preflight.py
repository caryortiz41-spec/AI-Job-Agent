"""Only public same-origin native POST forms qualify for live attempts."""
import unittest
from unittest.mock import patch
from app.native_live_preflight import verify

class NativeReleasePreflightTests(unittest.TestCase):
    URL='https://jobs.lever.co/example/42'
    class Reader:
        def __init__(self,*a,**kw):pass
        def get(self,url):
            return 200,{},b'<form data-ats="lever" action="/apply" method="post"><input name="email" type="email" required><button type="submit">Submit application</button></form>'
    class Javascript:
        def __init__(self,*a,**kw):pass
        def get(self,url):
            return 200,{},b'<form id="application-form" class="application--form" method="get"><input id="email"></form>'
    class Redirect:
        def __init__(self,*a,**kw):pass
        def get(self,url):
            return 302,{'location':'https://other.example'},b''
    def test_native_candidate_preflight_is_anonymous_and_read_only(self):
        with patch('app.application_browser.engine.safe_url',return_value=self.URL):
            result=verify(self.URL,reader_factory=self.Reader)
        self.assertTrue(result['native_post_supported'])
    def test_js_and_redirect_cannot_pass(self):
        with patch('app.application_browser.engine.safe_url',return_value=self.URL):
            for reader in (self.Javascript,self.Redirect):
                with self.subTest(reader=reader.__name__),self.assertRaisesRegex(ValueError,'native POST'):
                    verify(self.URL,reader_factory=reader)
    def test_untrusted_host_blocked(self):
        with patch('app.application_browser.engine.safe_url',return_value='https://example.com/job'):
            with self.assertRaisesRegex(ValueError,'host'):
                verify('https://example.com/job',reader_factory=self.Reader)
if __name__=='__main__':unittest.main()
