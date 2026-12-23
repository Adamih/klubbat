"""Expose the FTS index's term list, used to expand queries to word forms.

fts5vocab is a read-only view over the index: it stores nothing itself and is
always in sync.
"""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0011_labelled_examples"),
    ]

    operations = [
        migrations.RunSQL(
            sql=(
                "CREATE VIRTUAL TABLE IF NOT EXISTS search_documentvocab "
                "USING fts5vocab('search_documentfts', 'row')"
            ),
            reverse_sql="DROP TABLE IF EXISTS search_documentvocab",
        ),
    ]
