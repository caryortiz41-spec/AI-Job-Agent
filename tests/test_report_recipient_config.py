"""Local report destinations must remain private and SMTP must honor message To."""
from email.message import EmailMessage
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock,patch
import json,unittest

from app import report_recipient_config as cfg
from app import daily_email_delivery as smtp


class RecipientConfigTests(unittest.TestCase):
    def test_no_private_file_fails_closed(self):
        with TemporaryDirectory() as root, patch.object(cfg,'CONFIG',Path(root)/'missing.json'):
            self.assertEqual(cfg.recipient('daily'),'')
            self.assertEqual(cfg.recipient('attorney'),'')

    def test_owner_only_file_and_unsafe_permissions(self):
        with TemporaryDirectory() as root:
            p=Path(root)/'report_recipients.json'
            p.write_text(json.dumps({'daily':'test@example.invalid','attorney':'legal@example.invalid'}))
            p.chmod(0o600)
            with patch.object(cfg,'CONFIG',p):
                self.assertEqual(cfg.recipient('daily'),'test@example.invalid')
                self.assertEqual(cfg.recipient('attorney'),'legal@example.invalid')
                p.chmod(0o644)
                self.assertEqual(cfg.recipient('daily'),'')
                p.chmod(0o600)
                link=Path(root)/'link.json';link.symlink_to(p)
                with patch.object(cfg,'CONFIG',link):self.assertEqual(cfg.recipient('daily'),'')

    def test_transport_uses_message_recipient_not_daily_report_constant(self):
        message=EmailMessage()
        message['From']='sender@example.invalid'
        message['To']='legal@example.invalid'
        message.set_content('synthetic test only')
        server=MagicMock()
        server.mail.return_value=(250,b'ok')
        server.rcpt.return_value=(250,b'ok')
        server.data.return_value=(250,b'ok')
        server.login.return_value=(235,b'ok')
        config={'tls':'ssl','host':'smtp.example.invalid','port':465,'sender':'sender@example.invalid','username':'sender@example.invalid'}
        with patch.object(smtp.smtplib,'SMTP_SSL',return_value=server):
            smtp.transport(message,config,'synthetic-password')
        server.rcpt.assert_called_once_with('legal@example.invalid')

    def test_transport_refuses_blank_destination_before_smtp_envelope_delivery(self):
        message=EmailMessage();message['From']='sender@example.invalid';message.set_content('synthetic test only')
        server=MagicMock();server.mail.return_value=(250,b'ok')
        config={'tls':'ssl','host':'smtp.example.invalid','port':465,'sender':'sender@example.invalid','username':'sender@example.invalid'}
        with patch.object(smtp.smtplib,'SMTP_SSL',return_value=server):
            with self.assertRaises(smtp.DeliveryError):smtp.transport(message,config,'synthetic-password')
        server.rcpt.assert_not_called();server.data.assert_not_called()

if __name__=='__main__':unittest.main()
