"""Read-only navigation populations from the dashboard's authoritative overview."""
from sqlalchemy import text,inspect
from app.ui_context import overview

def records(db,view):
    data=overview(db)
    if view=='attention':return data['all_attention']
    bind=db.get_bind() if hasattr(db,'get_bind') else db
    if view in ('prepared','history'):
        values=[dict(r) for r in db.execute(text('SELECT * FROM browser_applications ORDER BY id DESC')).mappings()] if inspect(bind).has_table('browser_applications') else []
        if view=='history':return values
        lookup={r['id']:r for r in values}
        # Preserve completion evidence even if a legacy summary row is missing.
        return [lookup.get(id,dict(id=id,job_id=None,company='Employer not recorded',title='Historical preparation #'+str(id),state='Completion event recorded; current summary unavailable',platform=None,updated_at=None,summary_missing=True)) for id in sorted(data['prepared_ids'],reverse=True)]
    if view in ('covers','cover-history'):
        if not inspect(bind).has_table('cover_letter_records'):return []
        values=[dict(r) for r in db.execute(text('SELECT c.*,j.company,j.title FROM cover_letter_records c LEFT JOIN jobs j ON j.id=c.job_id ORDER BY c.id DESC')).mappings()]
        return [r for r in values if r['id'] in data['ready_cover_ids']] if view=='covers' else values
    raise ValueError('Unknown dashboard card view')
