"""Single-column, selectable-text resume PDFs with bounded readable layout fitting."""
import argparse
from io import BytesIO
from pathlib import Path
import re
from xml.sax.saxutils import escape

from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, HRFlowable, Spacer

FONT_DIR = Path(__file__).resolve().parent / 'static' / 'fonts'
for name, suffix in (('ResumeSans',''),('ResumeSans-Bold','-Bold'),('ResumeSans-Italic','-Oblique'),('ResumeSans-BoldItalic','-BoldOblique')):
    pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / ('DejaVuSans'+suffix+'.ttf'))))
pdfmetrics.registerFontFamily('ResumeSans',normal='ResumeSans',bold='ResumeSans-Bold',italic='ResumeSans-Italic',boldItalic='ResumeSans-BoldItalic')


def inline_format(text):
    text = escape(text.strip())
    text = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', text)
    return re.sub(r'(?<!\*)\*([^*]+)\*(?!\*)', r'<i>\1</i>', text)


def _build(lines, size, leading):
    target=BytesIO()
    doc=SimpleDocTemplate(target,pagesize=(612,792),rightMargin=40,leftMargin=40,
                          topMargin=32,bottomMargin=32,title='Professional Resume',author='AI Job Agent')
    common=dict(fontName='ResumeSans',fontSize=size,leading=leading,spaceAfter=3)
    styles={
        'name':ParagraphStyle('Name',fontName='ResumeSans-Bold',fontSize=18,leading=23,alignment=TA_CENTER,spaceAfter=5,keepWithNext=True),
        'contact':ParagraphStyle('Contact',alignment=TA_CENTER,**common),
        'body':ParagraphStyle('Body',**common),
        'date':ParagraphStyle('Date',keepWithNext=True,**common),
        'section':ParagraphStyle('Section',fontName='ResumeSans-Bold',fontSize=size+1,leading=leading+1,spaceBefore=9,spaceAfter=4,keepWithNext=True,textColor=colors.HexColor('#17365D')),
        'role':ParagraphStyle('Role',fontName='ResumeSans-Bold',fontSize=size,leading=leading,spaceBefore=5,spaceAfter=2,keepWithNext=True),
        'bullet':ParagraphStyle('Bullet',leftIndent=11,firstLineIndent=0,bulletIndent=0,bulletFontName='ResumeSans',bulletFontSize=size,**common),
    }
    story=[]; first=True; before_section=True
    for raw in lines:
        line=raw.strip()
        if not line: continue
        if line=='---':
            story.extend([Spacer(1,3),HRFlowable(width='100%',thickness=.4,color=colors.HexColor('#D5DAE0'))]);continue
        heading=re.match(r'^(#{1,3})\s+(.+)$',line)
        if heading:
            level=len(heading[1]);text=heading[2]
            if level==1 and first:
                style='name';first=False
            else:
                style='role' if level==3 else 'section';before_section=False
            story.append(Paragraph(inline_format(text),styles[style]));continue
        if line.startswith('**') and line.endswith('**') and line.count('**')==2:
            text=line[2:-2];style='section' if text.isupper() else 'role'
            before_section=False
            story.append(Paragraph(inline_format(text),styles[style]));continue
        bullet=re.match(r'^[-+*•\x7f]\s+(.+)$',line)
        if bullet:
            story.append(Paragraph(inline_format(bullet[1]),styles['bullet'],bulletText='•'));continue
        style='contact' if before_section else ('date' if re.search(r'\|\s*(?:Jan\s+)?(?:19|20)\d{2}',line) else 'body')
        story.append(Paragraph(inline_format(line),styles[style]))
    if not story:raise ValueError('The Markdown resume is empty.')
    doc.build(story)
    return target.getvalue()


def convert_markdown_to_pdf(markdown_path):
    markdown_path=Path(markdown_path).expanduser().resolve()
    if not markdown_path.is_file():raise FileNotFoundError(markdown_path)
    lines=markdown_path.read_text(encoding='utf-8').splitlines()
    # Reflow the same text; never truncate facts or shrink below readable 9-point.
    for size,leading in ((10,13),(9.5,12),(9,11.5)):
        data=_build(lines,size,leading)
        if len(PdfReader(BytesIO(data)).pages)<=2:break
    pdf_path=markdown_path.with_suffix('.pdf');pdf_path.write_bytes(data)
    return pdf_path


def main():
    parser=argparse.ArgumentParser();parser.add_argument('markdown_file');args=parser.parse_args()
    print(f'PDF generated successfully: {convert_markdown_to_pdf(args.markdown_file)}')

if __name__=='__main__':main()
