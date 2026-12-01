"""Auditable keyword overlap, not qualification evidence or a match score.

Each signal is grounded in known work areas and must appear both in the
posting and the saved career profile. No semantic equivalence is inferred.
"""
import re

SKILLS = {
    'Active Directory': r'\b(?:Active Directory|\bAD\b)\b',
    'Microsoft 365': r'\b(?:Microsoft 365|M365|Office\s*365)\b',
    'PowerShell': r'\bPowerShell\b',
    'Windows Server': r'\bWindows\s+Server\b',
    'Linux': r'\bLinux\b',
    'Network infrastructure': r'\b(?:network infrastructure|network engineering|LAN/WAN)\b',
    'Wi-Fi': r'\b(?:Wi-Fi|wireless networks?|wireless infrastructure)\b',
    'SD-WAN': r'\bSD[- ]WAN\b',
    'VMware': r'\bVMware\b',
    'Azure': r'\bAzure\b',
    'ServiceNow': r'\bServiceNow\b',
    'SAP': r'\bSAP\b',
    'RFID': r'\bRFID\b',
    'Healthcare IT': r'\b(?:healthcare IT|healthcare research|hospital IT|healthcare systems)\b',
    'HL7': r'\bHL7\b',
    'Vendor management': r'\bvendor (?:management|relationships)\b',
    'IT budgets': r'\b(?:IT budgets?|technology budget|IT expenditures)\b',
    'IT service operations': r'\b(?:service (?:delivery|operations|processes|management)|managed services?)\b',
    'Incident escalations': r'\b(?:incident escalations?|manage escalations?|escalation management)\b',
    'Technical stakeholders': r'\b(?:technical stakeholders?|business stakeholders?|stakeholder communication)\b',
    'IT support operations': r'\b(?:IT support operations?|end-user support|service desk|help ?desk|client support)\b',
}
PATTERNS={name:re.compile(pattern,re.I) for name,pattern in SKILLS.items()}

def overlap(description, profile):
    if not isinstance(description,str) or not isinstance(profile,str):return []
    return [name for name,pattern in PATTERNS.items()
            if pattern.search(description) and pattern.search(profile)]
