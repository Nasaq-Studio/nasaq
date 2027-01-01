from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from desk.models import Project, Runtime
from desk.providers import enforce_environment


class Command(BaseCommand):
    help = "Initialize the local runtime and a single non-admin owner."

    @transaction.atomic
    def handle(self, *args, **options):
        enforce_environment()
        Runtime.objects.get_or_create(pk=1)
        Project.objects.get_or_create(name="Nasaq Studio")
        users = get_user_model().objects
        if not users.filter(username="owner").exists():
            users.create_user(username="owner")  # Idenplane holds the password.
        call_command("clearsessions")
        call_command("idenplane_clear_sessions")
