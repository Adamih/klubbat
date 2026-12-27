import django.db.models.deletion
from django.db import migrations, models


def assign_authority(apps, schema_editor):
    """Give each case the authority of its documents' meetings.

    Cases without linked documents fall back to the only authority there is;
    build_cases recreates every case, so nothing is lost by dropping the rest.
    """
    Case = apps.get_model("core", "Case")
    Authority = apps.get_model("core", "Authority")
    authorities = list(Authority.objects.values_list("pk", flat=True)[:2])
    only = authorities[0] if len(authorities) == 1 else None
    for case in Case.objects.all():
        found = (
            Authority.objects.filter(bodies__meetings__document_associations__document__case_links__case=case)
            .values_list("pk", flat=True)
            .first()
        )
        case.authority_id = found or only
        if case.authority_id is None:
            case.delete()
        else:
            case.save(update_fields=["authority"])


class Migration(migrations.Migration):

    dependencies = [("core", "0014_decision_outcome_besvarad")]

    operations = [
        migrations.AddField(
            model_name="case",
            name="authority",
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.CASCADE, related_name="cases", to="core.authority"
            ),
        ),
        migrations.RunPython(assign_authority, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="case",
            name="authority",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE, related_name="cases", to="core.authority"
            ),
        ),
        migrations.AlterField(
            model_name="case",
            name="dnr",
            field=models.CharField(max_length=100),
        ),
        migrations.AddConstraint(
            model_name="case",
            constraint=models.UniqueConstraint(fields=("authority", "dnr"), name="uniq_case_authority_dnr"),
        ),
    ]
