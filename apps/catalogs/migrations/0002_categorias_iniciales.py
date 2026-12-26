from django.db import migrations


CATEGORIES = (
    ("Equipamiento de cómputo", "Computadora, monitor, teclado, ratón, impresora y periféricos."),
    ("Redes y conectividad", "Internet, Wi-Fi, cableado, puntos de acceso y conectividad interna."),
    ("Infraestructura", "Puertas, chapas, muros, pisos, techos, ventanas y filtraciones."),
    ("Instalación eléctrica", "Contactos, apagadores, iluminación, cableado e interrupciones."),
    ("Mobiliario", "Mesas, escritorios, sillas, estantes y pizarrones."),
    ("Equipamiento audiovisual", "Proyectores, pantallas, bocinas, controles y cableado."),
    ("Sanitarios e hidráulicos", "Fugas, lavabos, sanitarios, tuberías y agua."),
    ("Climatización y ventilación", "Aire acondicionado, ventiladores y ventilación."),
    ("Otro", "Casos sin clasificación adecuada."),
)


def create_categories(apps, schema_editor):
    category_model = apps.get_model("catalogs", "Categoria")
    for name, description in CATEGORIES:
        category_model.objects.get_or_create(
            nombre=name,
            defaults={"descripcion": description, "activa": True},
        )


def remove_categories(apps, schema_editor):
    category_model = apps.get_model("catalogs", "Categoria")
    category_model.objects.filter(nombre__in=[name for name, _ in CATEGORIES]).delete()


class Migration(migrations.Migration):
    dependencies = [("catalogs", "0001_initial")]

    operations = [migrations.RunPython(create_categories, remove_categories)]
