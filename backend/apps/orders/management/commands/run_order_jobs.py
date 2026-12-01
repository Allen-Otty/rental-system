from django.core.management.base import BaseCommand

from apps.orders.services import run_jobs


class Command(BaseCommand):
    help = "Expire stale offers, re-dispatch, cancel unanswered orders and auto-release delivered ones. Run every minute."

    def handle(self, *a, **k):
        self.stdout.write(str(run_jobs()))
