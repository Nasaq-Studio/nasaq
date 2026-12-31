import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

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
            return
        while True:
            close_old_connections()
            worked = step()
            if not worked:
                time.sleep(3)
