"""Drop the local search index: only the published site searches, in its own
index (worker/schema.sql), which is built from the versions' markdown.

Undoing this creates the index again and fills it."""

from importlib import import_module

from django.db import migrations

index = import_module("core.migrations.0008_search_documentfts")

FILL = """
INSERT INTO search_documentfts(rowid, title, text, document_id, version_id)
SELECT v.id, d.title, v.markdown, d.id, v.id
FROM core_documentversion v JOIN core_document d ON d.id = v.document_id
WHERE v.markdown != '';
"""


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0016_stockholm_documents"),
    ]

    operations = [
        migrations.RunSQL(
            sql="DROP TABLE IF EXISTS search_documentvocab",
            reverse_sql="CREATE VIRTUAL TABLE search_documentvocab USING fts5vocab('search_documentfts', 'row')",
        ),
        migrations.RunSQL(sql=index.REVERSE_SQL, reverse_sql=index.CREATE_SQL + FILL),
    ]
