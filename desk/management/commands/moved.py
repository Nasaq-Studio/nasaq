from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from desk import missions, providers
from desk.models import Event, Mission, Provider, Routine, Site


class Command(BaseCommand):
    help = "Turn off what works on the owner's computer only, after a move to a server."

    @transaction.atomic
    def handle(self, *args, **options):
        if not providers.in_production():
            raise CommandError("This is for a server. Nothing was changed.")
        owner = get_user_model().objects.filter(username="owner").first()
        if not owner:
            raise CommandError("There is no data yet. Restore a backup first.")
        for provider in Provider.objects.filter(enabled=True):
            if providers.blocked_reason(provider):
                providers.set_enabled(provider.pk, owner, False)
                self.stdout.write(f"Turned off the provider: {provider.name}")
        # Practice sites. Every other address is HTTPS.
        for site in Site.objects.filter(address__startswith="http:"):
            # One that is open would keep every other mission waiting.
            open_ones = (*Mission.OPEN, Mission.State.QUEUED)
            for mission in site.missions.filter(state__in=open_ones):
                missions.cancel(mission.pk)
            Routine.objects.filter(site=site, active=True).update(active=False)
            if not site.enabled:
                continue
            site.enabled = False
            site.save(update_fields=["enabled"])
            Event.objects.create(kind=Event.Kind.SITE_CHANGED, actor=owner)
            self.stdout.write(f"Turned off the practice site: {site.name}")
        self.stdout.write("Ready to start.")
