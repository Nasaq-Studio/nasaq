import logging
import time
from threading import Thread

from django.core.management.base import BaseCommand
from django.db import close_old_connections, connection

from desk import delegation, looks, missions, routines, suggestions, watching
from desk.providers import enforce_environment
from desk.services import step

log = logging.getLogger(__name__)


def paint(part):
    """Paint appearances beside the real work, because each picture takes minutes."""
    while True:
        try:
            close_old_connections()
            worked = looks.advance(part)
        except Exception:
            log.exception("The %s painter stopped for a moment", part)
            connection.close()
            worked = False
        if not worked:
            time.sleep(4)


class Command(BaseCommand):
    help = "Prepare one local draft at a time. No external actions."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        enforce_environment()
        if options["once"]:
            step()
            delegation.advance()
            routines.advance()
            watching.advance()
            missions.advance()
            suggestions.advance()
            for part in looks.PARTS:
                looks.advance(part)
            return
        for part in looks.PARTS:
            Thread(target=paint, args=(part,), daemon=True).start()
        while True:
            close_old_connections()
            worked = step()
            # One team step at a time, so a long request does not hold up the drafts.
            worked = delegation.advance() or worked
            worked = routines.advance() or worked
            worked = watching.advance() or worked
            worked = missions.advance() or worked
            if not worked:  # The owner is waiting for nothing.
                worked = suggestions.advance()
            if not worked:
                time.sleep(3)
