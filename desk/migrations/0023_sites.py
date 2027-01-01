"""Several sites instead of one. The account that was in use becomes the first."""

import django.db.models.deletion
from django.db import migrations, models


def first_site(apps, schema_editor):
    operator = apps.get_model("desk", "Operator").objects.filter(pk=1).first()
    used = [
        apps.get_model("desk", name)
        for name in ("Mission", "Permit", "Routine", "Watch")
    ]
    if not operator and not any(model.objects.exists() for model in used):
        return
    complete = operator and operator.username and operator.sealed_password
    site = apps.get_model("desk", "Site").objects.create(
        name="موقع التدريب",
        address="http://simulator.test",  # The password was sealed for this address.
        login="/login/",
        about="سوق شغل حر للتدريب. بيدوّر فيه على شغل، ويقدّم عليه، ويسلّمه كفريلانسر.",
        username=operator.username if operator else "",
        sealed_password=operator.sealed_password if operator else "",
        enabled=bool(complete),
    )
    for model in used:
        model.objects.update(site=site)
    notices = apps.get_model("desk", "Notice").objects
    notices.update(site=site)


def source():
    return [
        ("username", models.CharField(blank=True, max_length=150)),
        ("sealed_password", models.TextField(blank=True, editable=False)),
        ("enabled", models.BooleanField(default=True)),
        ("error", models.CharField(blank=True, max_length=20)),
        ("fails", models.PositiveSmallIntegerField(default=0)),
        ("retry_at", models.DateTimeField(null=True)),
    ]


def link(name, related):
    return migrations.AddField(
        model_name=name,
        name="site",
        field=models.ForeignKey(
            null=True,
            on_delete=django.db.models.deletion.PROTECT,
            related_name=related,
            to="desk.site",
        ),
    )


class Migration(migrations.Migration):
    dependencies = [
        ("desk", "0022_watching"),
    ]

    operations = [
        migrations.CreateModel(
            name="Site",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                *source(),
                ("name", models.CharField(max_length=60)),
                ("address", models.CharField(max_length=200)),
                ("login", models.CharField(default="/login/", max_length=200)),
                ("hosts", models.JSONField(default=list)),
                ("about", models.CharField(blank=True, max_length=500)),
                ("active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "ordering": ["pk"],
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(("active", True)),
                        fields=("address",),
                        name="one_active_site",
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="Inbox",
            fields=[
                *source(),
                (
                    "id",
                    models.PositiveSmallIntegerField(
                        default=1, primary_key=True, serialize=False
                    ),
                ),
                ("host", models.CharField(max_length=200)),
                ("port", models.PositiveIntegerField(default=993)),
                ("numbering", models.BigIntegerField(null=True)),
                ("last", models.BigIntegerField(default=0)),
                ("checked_at", models.DateTimeField(null=True)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("id", 1)), name="single_inbox"
                    )
                ],
            },
        ),
        link("mission", "missions"),
        link("permit", "permits"),
        link("routine", "routines"),
        link("watch", "watches"),
        link("notice", "+"),
        migrations.RunPython(first_site, migrations.RunPython.noop),
    ]
