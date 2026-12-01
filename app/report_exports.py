"""Professional XLSX (OOXML, no shared-environment dependency) and PDF exports."""
from datetime import datetime,timezone
from io import BytesIO
from pathlib import Path
from xml.etree.ElementTree import Element,SubElement,tostring
from xml.sax.saxutils import escape
import re
import math
import zipfile

HEADERS=['Company','Date Applied','Position Applied For','Response / Interview Status','Job Location','Application Method or Source','Employer Posting URL','Notes']
SUMMARY_LABELS={'resumes_prepared':'Completed resume-generation records (not applications)',
'applications_started_not_submitted':'Distinct browser applications started (not submissions)',
'forms_completed_not_submitted':'Distinct browser forms completed locally (not submissions)',
'applications_submitted':'Applications submitted with a usable recorded date',
'interviews_recorded':'Dated interviews recorded (not inferred from current status)',
'employer_responses_recorded':'Dated employer responses recorded',
'follow_ups_recorded':'Dated completed follow-ups recorded',
'jobs_saved_or_discovered':'Jobs saved/discovered locally (not applications or proof of personal research)',
'planned_activity_not_completed':'Planned activity / due dates (not counted as completed)',
'uncertain_records_excluded':'Unassigned/uncertain source rows across all dates (not weekly applications)'}


def application_rows(report):
    return [[item['company'],item['date'],item['position'],item['response'],item['location'],item['method'],item['url'],item['notes']] for item in report['applications']]


def grids(report):
    summary=[['Weekly Job Search Activity',report['start_date']+' through '+report['end_date']],['Generated at',report['generated_at']],['Time zone','America/New_York'],['Period',report['period_status']],['Record scope',report['notice']],[],['Metric','Count']]
    summary.extend([SUMMARY_LABELS.get(key,key),value] for key,value in report['summary'].items())
    summary.extend([[],['Accuracy rules','Saved, matched, queued, approved and resume-prepared jobs are not submissions. Scheduled follow-up dates are plans, not completion evidence.'],['Dates','Missing/unresolved dates are not silently assigned to this week. Original dates/timestamps and source IDs are retained in the snapshot and provenance.'],['Historical status','Current local status is shown as of generation; its change date is not assumed to be during the reporting week.']])
    from app.application_lifecycle import grid
    summary.extend([[],*grid({r['job_id']:r for r in report.get('application_lifecycle',[])})])
    applications=[['Weekly applications',report['start_date']+' through '+report['end_date']],[report['notice']],[],HEADERS]+application_rows(report)
    if not report['applications']:applications.append(['No submitted applications with a usable recorded date fall in this period.'])
    activity=[['Other dated activity (separate from applications)'],['Event Date','Type','Company','Position','Detail / Notes','Source','Entry timestamp','Evidence IDs']]
    for row in report['events']:activity.append([row['date'],row['activity_type'],row['company'],row['position'],row['detail'] or row['notes'],row['source'],row['entry_timestamp'],', '.join(row['source_ids'])])
    activity.append([]);activity.append(['Browser preparation (NOT submitted applications)']);activity.append(['Event date','Employer','Position','Preparation state','Audit code','Application ID','Original event timestamp'])
    for row in report.get('browser_preparation',[]):activity.append([row['date'],row['company'],row['title'],row['state'],row['code'],row['application_id'],row['occurred_at']])
    activity.append([]);activity.append(['Saved/discovered jobs (not submitted applications)']);activity.append(['Saved Date','Company','Position','Location','Listing Source','Original timestamp','Date note'])
    for row in report['saved_jobs']:activity.append([row['date'],row['company'],row['position'],row['location'],row['source'],row['recorded_at'],row['notes']])
    activity.append([]);activity.append(['Planned activity / due dates (not completed)']);activity.append(['Date','Type','Company','Position','Notes','Source ID'])
    for row in report['planned']:activity.append([row.get('date'),row.get('type'),row.get('company'),row.get('position'),row.get('notes'),row.get('source_id')])
    uncertain=[['Unassigned / uncertain records (all dates; excluded from weekly totals)'],['Company','Position','Recorded date','Raw date / timestamp','Issue','Source ID']]
    for row in report['uncertain']:uncertain.append([row.get('company'),row.get('position'),row.get('date') or 'Unknown',row.get('raw_date'),row['issue'],row.get('source_id')])
    for row in report['undated_status_observations']:uncertain.append([row['company'],row['position'],'Unknown','',row['status']+': '+row['issue'],row['source_id']])
    audit=[['Manual activity revision audit (all revisions; historical entries retained)'],['Activity ID','Revision','Type','Event date','Entered at (UTC)','Company','Position','Source','Notes','Correction reason','Planned','Voided']]
    for row in report['manual_audit']:audit.append([row['activity_id'],row['revision'],row['activity_type'],row.get('event_date') or 'Unknown',row['entered_at'],row['company'],row['position'],row['source'],row.get('notes'),row.get('correction_reason'),bool(row.get('is_planned')),bool(row.get('voided'))])
    provenance=[['Application evidence and original timestamps'],['Application date shown','Company','Position','Evidence ID','Source kind','Raw recorded date / timestamp','Date interpretation','Original source','Entry timestamp']]
    for application in report['applications']:
        for row in application['evidence']:provenance.append([application['date'],row['company'],row['position'],row['source_id'],'Explicit Date Applied / activity date' if row['explicit_date'] else 'Recorded submission / confirmation timestamp',row.get('raw_date'),row['date_note'],row['source'],row.get('entry_timestamp')])
    return [('Weekly Summary',summary,[70,70],7),('Applications',applications,[30,17,38,60,28,50,65,85],4),('Other Activity',activity,[22,30,30,38,65,45,32,32],2),('Unassigned Records',uncertain,[30,38,20,35,100,25],2),('Manual Audit',audit,[15,12,24,18,32,30,35,50,70,55,12,12],2),('Provenance',provenance,[20,30,35,25,40,35,65,55,32],2)]


def xml_text(value):
    return ''.join(character for character in str(value if value is not None else '') if character in '\t\n\r' or ord(character)>=32)


def col_name(number):
    out=''
    while number:
        number,remainder=divmod(number-1,26);out=chr(65+remainder)+out
    return out


def write_xlsx(report,path):
    ns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    rel='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    def tag(name):return '{'+ns+'}'+name
    sheets=grids(report)
    styles='''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="3"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font><font><b/><sz val="14"/><color rgb="FF17365D"/><name val="Calibri"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF17365D"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf><xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''
    with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as z:
        types=Element('Types',xmlns='http://schemas.openxmlformats.org/package/2006/content-types')
        for ext,kind in (('rels','application/vnd.openxmlformats-package.relationships+xml'),('xml','application/xml')):SubElement(types,'Default',Extension=ext,ContentType=kind)
        for name,kind in (('/xl/workbook.xml','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml'),('/xl/styles.xml','application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml')):SubElement(types,'Override',PartName=name,ContentType=kind)
        book=Element(tag('workbook'));sheet_nodes=SubElement(book,tag('sheets'))
        relationships=Element('Relationships',xmlns='http://schemas.openxmlformats.org/package/2006/relationships')
        for index,(name,grid,widths,header_row) in enumerate(sheets,1):
            SubElement(types,'Override',PartName=f'/xl/worksheets/sheet{index}.xml',ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml')
            SubElement(sheet_nodes,tag('sheet'),name=name,sheetId=str(index),attrib={'{'+rel+'}id':f'rId{index}'})
            SubElement(relationships,'Relationship',Id=f'rId{index}',Type=rel+'/worksheet',Target=f'worksheets/sheet{index}.xml')
            root=Element(tag('worksheet'))
            properties=SubElement(root,tag('sheetPr'));SubElement(properties,tag('pageSetUpPr'),fitToPage='1')
            views=SubElement(root,tag('sheetViews'));view=SubElement(views,tag('sheetView'),workbookViewId='0')
            SubElement(view,tag('pane'),ySplit=str(header_row),topLeftCell='A'+str(header_row+1),activePane='bottomLeft',state='frozen')
            columns=SubElement(root,tag('cols'))
            for i,width in enumerate(widths,1):SubElement(columns,tag('col'),min=str(i),max=str(i),width=str(width),customWidth='1')
            data=SubElement(root,tag('sheetData'))
            for row_num,row in enumerate(grid,1):
                row_node=SubElement(data,tag('row'),r=str(row_num))
                lines=max((sum(max(1,math.ceil(len(line)/max(1,widths[min(i,len(widths)-1)]-2))) for line in xml_text(value).split('\n')) for i,value in enumerate(row)),default=1)
                row_node.set('ht',str(min(409,max(32 if row_num==header_row else 18,lines*15+4))));row_node.set('customHeight','1')
                for column,value in enumerate(row,1):
                    style='1' if row_num==header_row else '2' if row_num==1 else '0'
                    cell=SubElement(row_node,tag('c'),r=col_name(column)+str(row_num),s=style)
                    if isinstance(value,(int,float)) and not isinstance(value,bool):SubElement(cell,tag('v')).text=str(value)
                    else:
                        # All external strings use inlineStr, never formulas, even when starting '='.
                        cell.set('t','inlineStr');inline=SubElement(cell,tag('is'));SubElement(inline,tag('t'),attrib={'{http://www.w3.org/XML/1998/namespace}space':'preserve'}).text=xml_text(value)
            if name=='Applications':SubElement(root,tag('autoFilter'),ref=f'A{header_row}:H{max(header_row,len(grid))}')
            SubElement(root,tag('printOptions'),horizontalCentered='1')
            SubElement(root,tag('pageMargins'),left='0.3',right='0.3',top='0.4',bottom='0.4',header='0.2',footer='0.2')
            SubElement(root,tag('pageSetup'),orientation='landscape',paperSize='1',fitToWidth='1',fitToHeight='0')
            z.writestr(f'xl/worksheets/sheet{index}.xml',tostring(root,encoding='utf-8',xml_declaration=True))
        SubElement(relationships,'Relationship',Id='rStyles',Type=rel+'/styles',Target='styles.xml')
        z.writestr('[Content_Types].xml',tostring(types,encoding='utf-8',xml_declaration=True));z.writestr('xl/workbook.xml',tostring(book,encoding='utf-8',xml_declaration=True));z.writestr('xl/styles.xml',styles)
        z.writestr('xl/_rels/workbook.xml.rels',tostring(relationships,encoding='utf-8',xml_declaration=True))
        z.writestr('_rels/.rels','''<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rBook" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>''')


def write_pdf(report,path):
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,LongTable,TableStyle,PageBreak
    from app.pdf_generator import FONT_DIR  # Registers the existing embedded Unicode fonts.
    styles={'title':ParagraphStyle('ReportTitle',fontName='ResumeSans-Bold',fontSize=16,leading=20,spaceAfter=8),
            'heading':ParagraphStyle('ReportHeading',fontName='ResumeSans-Bold',fontSize=11,leading=14,spaceBefore=12,spaceAfter=6),
            'body':ParagraphStyle('ReportBody',fontName='ResumeSans',fontSize=9,leading=12,spaceAfter=6),
            'cell':ParagraphStyle('ReportCell',fontName='ResumeSans',fontSize=8,leading=10.5,wordWrap='CJK')}
    def paragraph(value,style='cell'):
        return Paragraph(escape(xml_text(value)).replace('\n','<br/>'),styles[style])
    story=[paragraph('Weekly Job Search Activity','title'),paragraph(report['start_date']+' through '+report['end_date']+' | '+report['period_status'],'body'),paragraph('Generated '+report['generated_at']+' | Eastern reporting dates','body'),paragraph(report['notice'],'body')]
    def table(grid,widths,headers=True):
        if not grid:return
        rows=[[paragraph(value) for value in row] for row in grid]
        obj=LongTable(rows,colWidths=widths,repeatRows=1 if headers else 0,hAlign='LEFT',splitByRow=1,splitInRow=1)
        rules=[('VALIGN',(0,0),(-1,-1),'TOP'),('GRID',(0,0),(-1,-1),.3,colors.HexColor('#CBD5E1')),('LEFTPADDING',(0,0),(-1,-1),5),('RIGHTPADDING',(0,0),(-1,-1),5),('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5)]
        if headers:rules.extend([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#E2E8F0')),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#F8FAFC')])])
        obj.setStyle(TableStyle(rules));story.append(obj);story.append(Spacer(1,8))
    story.append(paragraph('Weekly summary','heading'));table([['Recorded metric','Count']]+[[SUMMARY_LABELS[k],v] for k,v in report['summary'].items()],[640,92])
    if report.get('application_lifecycle'):
        from app.application_lifecycle import NOTICE
        story.append(paragraph('Current Application Lifecycle — not new events','heading'))
        story.append(paragraph(NOTICE,'body'))
        table([['Employer / position','Recorded date','Derived lifecycle']]+[[r['company']+' / '+r['title'],r['application_date'] or 'Awaiting Date Verification',r['label']] for r in report['application_lifecycle']],[320,160,252])
    story.append(paragraph('Submitted applications','heading'))
    if report['applications']:
        table([HEADERS]+application_rows(report),[87,60,96,96,75,80,128,110])
    else:story.append(paragraph('No submitted applications with a usable recorded date fall in this period. This describes the local records, not independently established activity.','body'))
    story.append(paragraph('Other dated activity — not additional applications','heading'))
    if report['events']:table([['Date','Type','Company / Position','Recorded detail / source']]+[[x['date'],x['activity_type'],x['company']+' / '+x['position'],(x['detail'] or x['notes'])+' | '+x['source']+' | Entry: '+x['entry_timestamp']] for x in report['events']],[65,85,200,382])
    else:story.append(paragraph('No dated interview, response or completed follow-up events recorded in this period.','body'))
    if report.get('browser_preparation'):
        story.append(paragraph('Browser preparation — not submitted applications','heading'))
        table([['Date / application','Employer / role','State / audit event']]+[[x['date']+' / '+str(x['application_id']),str(x['company'] or '')+' / '+str(x['title'] or ''),x['state']+' | '+x['code']] for x in report['browser_preparation']],[130,300,302])
    story.append(paragraph('Jobs saved/discovered locally — separate from applications','heading'))
    if report['saved_jobs']:table([['Recorded date','Company / Position','Listing source / timestamp interpretation']]+[[x['date'],str(x['company'] or '')+' / '+str(x['position'] or ''),str(x['source'] or 'Not recorded')+' | '+x['notes']] for x in report['saved_jobs']],[90,320,322])
    else:story.append(paragraph('No saved/discovered jobs have a recorded date within this period.','body'))
    if report['planned']:
        story.append(paragraph('Planned activity and due dates — not completed','heading'));table([['Date','Plan','Company / Position','Notes']]+[[x.get('date'),x.get('type'),str(x.get('company') or '')+' / '+str(x.get('position') or ''),x.get('notes')] for x in report['planned']],[70,130,230,302])
    issues=report['uncertain']+report['undated_status_observations']
    if issues:
        story.append(paragraph('Unassigned dates and uncertain records — not weekly application counts','heading'))
        table([['Evidence','Company / Position','Recorded date / issue']]+[[x.get('source_id'),str(x.get('company') or '')+' / '+str(x.get('position') or ''),str(x.get('raw_date') or 'Date unknown')+' | '+x.get('issue','')] for x in issues],[95,230,407])
    if report['manual_audit']:
        story.append(paragraph('Manual-entry audit trail — all revisions','heading'))
        table([['Entry / Revision','Event date / type','Entry timestamp / source','Correction / state']]+[[str(x['activity_id'])+' / '+str(x['revision']),str(x.get('event_date') or 'Unknown')+' / '+x['activity_type'],x['entered_at']+' | '+x['source'],str(x.get('correction_reason') or 'Initial entry')+(' | Voided' if x.get('voided') else '')+(' | Planned' if x.get('is_planned') else '')] for x in report['manual_audit']],[90,160,270,212])
    story.append(paragraph('Source IDs, original timestamps and the generation snapshot are included in the XLSX provenance sheets and companion JSON. Current statuses are not assumed to have occurred during this week.','body'))
    def footer(canvas,doc):
        canvas.setFont('ResumeSans',7);canvas.drawString(30,16,'Local activity records — not independently verified employer records');canvas.drawRightString(762,16,'Page '+str(doc.page))
    document=SimpleDocTemplate(str(path),pagesize=(792,612),leftMargin=30,rightMargin=30,topMargin=28,bottomMargin=30,title='Weekly Job Search Activity',author='AI Job Agent')
    document.build(story,onFirstPage=footer,onLaterPages=footer)
