from django.core.management.base import BaseCommand

from web.notifications import run_due_rules


class Command(BaseCommand):
    help = 'Send due notification rules through AgentMail.'

    def handle(self, *args, **options):
        results = run_due_rules()
        if not results:
            self.stdout.write('No notification rules were due.')
            return
        for result in results:
            self.stdout.write(f'{result.rule.name}: {result.status}')
