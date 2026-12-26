from django.contrib.auth.decorators import login_required
from django.db import connection
from django.http import JsonResponse
from django.shortcuts import render

from apps.catalogs.models import Ubicacion


@login_required
def home(request):
    needs_location = (
        request.user.has_perm("catalogs.manage_ubicacion")
        and not Ubicacion.objects.filter(activa=True).exists()
    )
    return render(request, "core/home.html", {"needs_location": needs_location})


def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        cursor.fetchone()
    return JsonResponse({"status": "ok", "database": connection.vendor})
