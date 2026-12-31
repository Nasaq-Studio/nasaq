from django.db import migrations

QWEN = "Qwen · Local"


def move_fixed_models(apps, schema_editor):
    """Keep old labels and offer the two former built-in models, disabled."""
    Turn = apps.get_model("desk", "Turn")
    Provider = apps.get_model("desk", "Provider")
    ModelEntry = apps.get_model("desk", "ModelEntry")
    Event = apps.get_model("desk", "Event")
    turns = Turn.objects.order_by()
    used_qwen = turns.filter(source__in=["qwen", "fallback"]).exists()
    used_dl = turns.filter(source="dl").exists()
    turns.filter(source="workspace").update(source="")
    turns.filter(source="qwen").update(source=QWEN, on_device=True)
    turns.filter(source="fallback").update(source=QWEN, on_device=True, fallback=True)
    turns.filter(source="dl").update(source="DeepSeek · dl.new")
    rows = [
        (used_qwen, "Qwen (محلي)", "http://brain:8080/v1", True, "qwen3-1.7b", 480),
        (
            used_dl,
            "DeepSeek (dl.new)",
            "https://api.dl.new/v1",
            False,
            "deepseek/deepseek-v4.1-flash-1214",
            4096,
        ),
    ]
    for used, name, url, share_notes, identifier, limit in rows:
        if not used or Provider.objects.filter(name=name).exists():
            continue
        provider = Provider.objects.create(
            name=name, kind="openai_compatible", base_url=url, share_notes=share_notes
        )
        ModelEntry.objects.create(
            provider=provider, identifier=identifier, max_output=limit, enabled=True
        )
        Event.objects.create(kind="provider_added", provider=provider)


class Migration(migrations.Migration):
    dependencies = [("desk", "0008_turn_source")]

    operations = [migrations.RunPython(move_fixed_models)]
