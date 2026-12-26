from django.core.management.base import BaseCommand

from apps.accounts.roles import BUSINESS_ROLES, synchronize_roles_and_permissions


class Command(BaseCommand):
    help = "Crea los roles iniciales y sincroniza sus permisos de forma idempotente."

    def handle(self, *args, **options):
        synchronize_roles_and_permissions()
        self.stdout.write(self.style.SUCCESS(f"Roles sincronizados: {', '.join(BUSINESS_ROLES)}"))
