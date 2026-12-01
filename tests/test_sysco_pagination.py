"""Sysco importer pagination safety and read-only discovery tests."""
import unittest
from app.sysco_direct_search import all_cards, eligible_title, INDEX

class Response:
    def __init__(self,html,url):
        self.text,self.url=html,url
    def raise_for_status(self):pass

class PaginationTests(unittest.TestCase):
    def test_two_pages_deduplicate_and_stop(self):
        job='<a href="/en/job/houston/senior-network-engineer/1105/123456789">Senior Network Engineer</a>'
        first=job+'<a class="next" href="/en/category/technology-jobs/1105/8750096/1/2">Next</a>'
        second=job+'<a class="next disabled" href="/en/category/technology-jobs/1105/8750096/1/2">Next</a>'
        def get(url,**kwargs):
            return Response(first if url==INDEX else second,url)
        jobs,pages=all_cards(get)
        self.assertEqual(pages,2)
        self.assertEqual(len(jobs),1)
    def test_off_domain_next_rejected(self):
        html='<a class="next" href="https://example.net/en/category/technology-jobs/1105/8750096/1/2">Next</a>'
        with self.assertRaisesRegex(ValueError,'Unsafe'):
            all_cards(lambda url,**kw:Response(html,url))
    def test_repeat_page_cycle_rejected(self):
        html='<a class="next" href="/en/category/technology-jobs/1105/8750096/1/1">Next</a>'
        with self.assertRaisesRegex(ValueError,'visited'):
            all_cards(lambda url,**kw:Response(html,url))
    def test_target_titles(self):
        self.assertTrue(eligible_title('Directory Services, Service Owner'))
        self.assertTrue(eligible_title('Senior Network Engineer'))
        self.assertFalse(eligible_title('Warehouse Selector'))

if __name__=='__main__':unittest.main()
