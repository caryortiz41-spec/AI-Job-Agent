"""Discord's official Greenhouse ATS integration keeps other searches unchanged."""
import unittest
from app.greenhouse_search import BOARDS,relevant_board_title,board_us_eligible

class DiscordGreenhouseTests(unittest.TestCase):
    def test_discord_board_added_without_replacing_nationwide_feeds(self):
        self.assertEqual(BOARDS['discord'],'Discord')
        for board in ('stripe','greenhouse','anthropic','upstack','coretelligent'):
            self.assertIn(board,BOARDS)

    def test_discord_security_and_it_roles_are_in_scope(self):
        for role in ('Engineering Manager, Platform Security','Senior Platform Security Engineer',
                     'Staff Technical Program Manager, Security + IT','Staff Software Engineer, Enterprise Platform'):
            self.assertTrue(relevant_board_title('discord',role),role)
        for role in ('Manager, Global Indirect Tax','Engineering Manager, Machine Learning (Safety)',
                     'Concept Artist'):
            self.assertFalse(relevant_board_title('discord',role),role)
        self.assertFalse(relevant_board_title('stripe','Engineering Manager, Platform Security'))

    def test_discord_explicit_us_remote_regions_only(self):
        for loc in ('Remote (West Coast)','Remote (California, Washington, and Oregon Only)',
                    'San Francisco Bay Area','Remote (US)'):
            self.assertTrue(board_us_eligible('discord',loc),loc)
        self.assertFalse(board_us_eligible('discord','Lisbon, Portugal'))
        self.assertFalse(board_us_eligible('stripe','Remote (West Coast)'))

if __name__=='__main__':unittest.main()
