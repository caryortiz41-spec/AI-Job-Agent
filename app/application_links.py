"""Validate stored external links without fetching or rewriting them."""
import ipaddress
import re
from urllib.parse import urlsplit


def https_application_url(value):
    """Return the original URL only if it is an unambiguous absolute HTTPS URL."""
    if not isinstance(value, str) or not value:
        return None
    if any(character.isspace() or ord(character) < 32 or ord(character) == 127
           for character in value) or '\\' in value:
        return None
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        if (parsed.scheme.lower() != 'https' or not parsed.netloc or not host
                or parsed.username is not None or parsed.password is not None):
            return None
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            return None
        try:
            ipaddress.ip_address(host)
        except ValueError:
            hostname = host.encode('idna').decode('ascii').rstrip('.')
            if len(hostname) > 253 or any(
                not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label)
                for label in hostname.split('.')
            ):
                return None
    except (ValueError, UnicodeError):
        return None
    return value
