from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from apps.payments.reconciliation import wallet_discrepancies, escrow_discrepancy


class Command(BaseCommand):
    help = "Read-only internal ledger and escrow consistency check (run outside any existing transaction)."

    def handle(self, *args, **options):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            discrepancies = list(wallet_discrepancies())
            escrow = escrow_discrepancy()
        for item in discrepancies:
            self.stderr.write(str(item))
        if escrow:
            self.stderr.write("Escrow: " + str(escrow))
        if discrepancies or escrow:
            raise CommandError("Internal reconciliation failed; investigate without changing balances.")
        self.stdout.write(self.style.SUCCESS("Internal wallet and escrow checks passed. Provider settlement not checked."))
