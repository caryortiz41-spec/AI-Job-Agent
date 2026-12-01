"""Title-only, auditable review categories. Not a qualification or match score.

Specialized SOX, accounting, product engineering and application development
work must not inherit IT-operations priority just from 'infrastructure' or 'IT'.
"""
import re

SPECIALIZED = re.compile(
    r'\b(?:SOX|asset accounting|tax|financial reporting|controller|'
    r'product engineering|software engineering|software engineer|'
    r'data engineering|data infrastructure|machine learning|ML infrastructure|'
    r'physical security|finance systems|finance and strategy|'
    r'application engineering|application development|IT development|'
    r'commerce|GTM systems|procurement|sourcing)\b',re.I)
DIRECT = re.compile(
    r'\b(?:IT manager|IT operations manager|IT infrastructure manager|'
    r'infrastructure manager|infrastructure director|'
    r'director of IT operations|director of infrastructure|'
    r'systems administration manager|lead systems administrator|'
    r'IT service delivery manager|service delivery manager|'
    r'directory services[, ]+service owner|'
    r'IT support manager|IT director)\b',re.I)
ENGINEERING = re.compile(
    r'\b(?:senior systems engineer|systems engineer|network engineer|'
    r'network architect|systems administrator|infrastructure engineer|'
    r'cloud infrastructure engineer|network operations|'
    r'IT support specialist|IT site specialist)\b',re.I)
PROGRAM = re.compile(
    r'\b(?:technical program manager|IT project manager|information technology\s*\(IT\)\s*project manager|'
    r'technology program manager|TPM manager|'
    r'deputy program director|technical delivery lead)\b',re.I)
RELATED = re.compile(
    r'\b(?:identity governance|cybersecurity|security engineering|'
    r'IT operations|enterprise applications|cloud|SAP|help desk|'
    r'service desk|field support|technical support|infrastructure)\b',re.I)

GROUPS = (
    'Direct IT operations leadership',
    'Hands-on infrastructure and systems',
    'Technical program / delivery',
    'Related technology specialization',
    'Specialized domain: verify transferability',
    'Other: manual relevance review',
)

def classify_title(title):
    title=title if isinstance(title,str) else ''
    if SPECIALIZED.search(title):
        return 4,GROUPS[4],'Specialist domain in title; common technology terms do not establish operational leadership fit'
    for level,pattern in ((0,DIRECT),(1,ENGINEERING),(2,PROGRAM),(3,RELATED)):
        if pattern.search(title):
            return level,GROUPS[level],'Title indicates a possible workstream; validate actual duties and requirements'
    return 5,GROUPS[5],'Title alone does not establish a target IT workstream'
