"""Migration and admin workflow for independent labelled examples."""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.models import Decision, LabelledExample, Tag, Topic


@pytest.mark.django_db(transaction=True)
def test_migration_preserves_manual_examples_and_removes_overrides(stored_version):
    document, version = stored_version
    version.markdown = "Texten handlar om ett bibliotek."
    version.save(update_fields=["markdown"])
    old = [("core", "0010_decision_page_vote_page_documentpage")]
    executor = MigrationExecutor(connection)
    new = executor.loader.graph.leaf_nodes("core")  # the checks below use the current models
    executor.migrate(old)
    try:
        apps = executor.loader.project_state(old).apps
        LegacyTag = apps.get_model("core", "Tag")
        LegacyDecision = apps.get_model("core", "Decision")
        LegacyTopic = apps.get_model("core", "Topic")
        topic = LegacyTopic.objects.create(slug="kultur", label="Kultur och fritid")
        decision = LegacyDecision.objects.create(
            document_version_id=version.pk, sequence=1,
            printed_agenda_title="Nytt bibliotek", decision_text="Kommunfullmäktige beslutar att öppna biblioteket.",
            parser_version="test",
        )
        LegacyTag.objects.create(document_id=document.pk, topic=topic, is_manual=True, classifier_version="manual")
        LegacyTag.objects.create(decision=decision, topic=topic, is_manual=True, classifier_version="manual")
        generated = LegacyTag.objects.create(
            document_id=document.pk, topic=LegacyTopic.objects.create(slug="skola", label="Skola"),
            is_manual=False, classifier_version="topic-centroid-v2",
        )
        executor = MigrationExecutor(connection)
        executor.migrate(new)
        examples = list(LabelledExample.objects.order_by("pk"))
        assert len(examples) == 2
        assert {example.topic_id for example in examples} == {topic.pk}
        by_title = {example.title: example for example in examples}
        assert by_title[document.title].text == version.markdown
        assert by_title[document.title].source_url == document.primary_source_url
        assert by_title["Nytt bibliotek"].text == decision.decision_text
        assert by_title["Nytt bibliotek"].source_url == version.original_url
        assert list(Tag.objects.values_list("pk", flat=True)) == [generated.pk]
        # Neither source deletion nor reparsing can cascade into example data.
        document.delete()
        assert LabelledExample.objects.count() == 2
    finally:
        MigrationExecutor(connection).migrate(new)
