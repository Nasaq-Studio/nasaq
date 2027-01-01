import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from desk import delegation, missions, suggestions
from desk.providers import enforce_environment
from desk.services import step


class Command(BaseCommand):
    help = "Prepare one local draft at a time. No external actions."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        enforce_environment()
        if options["once"]:
            step()
            delegation.advance()
            missions.advance()
            suggestions.advance()
            return
        while True:
            close_old_connections()
            worked = step()
            # One team step at a time, so a long request does not hold up the drafts.
            worked = delegation.advance() or worked
            worked = missions.advance() or worked
            if not worked:  # The owner is waiting for nothing.
                worked = suggestions.advance()
            if not worked:
                time.sleep(3)
