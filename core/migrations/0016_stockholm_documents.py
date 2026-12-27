"""Longer URLs, the debate protocol type, and a key for republished files.

SQLite rebuilds a table to alter it, which fails while the search index's
triggers refer to it and would drop the triggers with the old table. They are
removed first and created again afterwards.
"""

from django.db import migrations, models


DROP_TRIGGERS = """
DROP TRIGGER IF EXISTS search_documentfts_ai;
DROP TRIGGER IF EXISTS search_documentfts_ad;
DROP TRIGGER IF EXISTS search_documentfts_au;
"""

CREATE_TRIGGERS = """
CREATE TRIGGER search_documentfts_ai AFTER INSERT ON core_documentversion
WHEN new.markdown != ''
BEGIN
    INSERT INTO search_documentfts(rowid, title, text, document_id, version_id)
    SELECT new.id, d.title, new.markdown, d.id, new.id
    FROM core_document d WHERE d.id = new.document_id;
END;
CREATE TRIGGER search_documentfts_ad AFTER DELETE ON core_documentversion
BEGIN
    DELETE FROM search_documentfts WHERE rowid = old.id;
END;
CREATE TRIGGER search_documentfts_au AFTER UPDATE ON core_documentversion
WHEN old.markdown IS NOT new.markdown
BEGIN
    DELETE FROM search_documentfts WHERE rowid = old.id;
    INSERT INTO search_documentfts(rowid, title, text, document_id, version_id)
    SELECT new.id, d.title, new.markdown, d.id, new.id
    FROM core_document d WHERE d.id = new.document_id;
END;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0015_case_authority'),
    ]

    operations = [
        migrations.RunSQL(sql=DROP_TRIGGERS, reverse_sql=CREATE_TRIGGERS),
        migrations.AddField(
            model_name='document',
            name='content_key',
            field=models.CharField(blank=True, db_index=True, max_length=64),
        ),
        migrations.AlterField(
            model_name='document',
            name='doc_type',
            field=models.CharField(choices=[('kallelse', 'Kallelse'), ('foredragningslista', 'Föredragningslista'), ('protokoll', 'Protokoll'), ('debattprotokoll', 'Protokoll med debatt'), ('arende', 'Ärende'), ('bilaga', 'Bilaga'), ('motion', 'Motion'), ('interpellation', 'Interpellation'), ('fraga', 'Fråga'), ('yttrande', 'Yttrande'), ('annat', 'Övrigt')], default='annat', max_length=30),
        ),
        migrations.AlterField(
            model_name='document',
            name='primary_source_url',
            field=models.URLField(max_length=1000, unique=True),
        ),
        migrations.AlterField(
            model_name='documentversion',
            name='original_url',
            field=models.URLField(max_length=1000),
        ),
        migrations.RunSQL(sql=CREATE_TRIGGERS, reverse_sql=DROP_TRIGGERS),
    ]
