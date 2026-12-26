# Gestión de incidencias

Mesa de ayuda para registrar fallas de infraestructura y equipo, asignar responsables y seguir cada caso hasta su cierre. Cada incidencia conserva un folio, una cronología y las evidencias de atención. El panel permite consultar la carga de trabajo y descargar informes PDF.

**Django 5.2 · PostgreSQL 18 · Bootstrap 5 · Chart.js · Docker Compose**

[Instalación](#instalación-local) · [Primer caso](#primer-caso) · [Permisos](#roles-y-permisos) · [Pruebas](#pruebas)

![Panel de seguimiento con 16 incidencias de ejemplo en seis estados](docs/panel.png)

*Captura de una sesión de prueba con datos ficticios. La instalación crea cuatro roles y nueve categorías editables. Empieza sin cuentas, ubicaciones, incidencias ni archivos adjuntos.*

## Instalación local

Se necesitan Git, Python 3 para generar la configuración y Docker con Compose v2 compatible con `--wait`. Usa una carpeta y volúmenes nuevos para esta edición.

```sh
git clone https://github.com/ASAPOMG/gestion-incidencias.git
cd gestion-incidencias
python3 configure.py
docker compose up --build -d --wait
docker compose exec web python manage.py createsuperuser
```

En Windows puedes usar `py configure.py`. Elige tu propio usuario y contraseña. Abre [la aplicación](http://127.0.0.1:8000/) e inicia sesión. La [comprobación de salud](http://127.0.0.1:8000/salud/) consulta PostgreSQL.

- El [configurador](configure.py) crea dos secretos aleatorios en `.env` y conserva el archivo si ya existe. Guarda una copia privada. No hay credenciales predeterminadas.
- Si el puerto 8000 está ocupado, cambia `APP_PORT` en `.env` antes de iniciar y usa el nuevo puerto en el navegador.
- El servicio web aplica migraciones y sincroniza los permisos de los roles al arrancar. Solo la web se publica en la interfaz local. PostgreSQL permanece en la red interna de Compose.
- Para detener los servicios usa `docker compose down`. Los volúmenes conservan la base y las fotos. Para volver a iniciar usa `docker compose up -d --wait`.

La configuración de Compose usa el servidor de desarrollo de Django. Para una instalación pública se necesitan una configuración de producción, HTTPS, un servidor WSGI o ASGI, copias de seguridad y almacenamiento privado de evidencias. Esta edición está pensada para instalaciones nuevas.

## Primer caso

![Inicio de una instalación nueva con la opción de crear la primera ubicación](docs/inicio.png)

1. Pulsa **Crear ubicación**. Por ejemplo, registra una sala y déjala activa. Puedes agrupar salas dentro de una sede.
2. En **Cuentas** crea un usuario con el rol **Responsable** y otro con **Dirección Administrativa**. Para probar los permisos usa sesiones separadas.
3. En **Registrar** describe una falla, elige categoría, ubicación y prioridad. Puedes adjuntar una foto. El sistema asigna un folio anual como `INC-2026-000001`.
4. Desde Dirección Administrativa asigna el caso. Con la cuenta responsable inicia la atención, agrega un seguimiento y registra la solución.
5. Desde Dirección revisa la solución y cierra el caso o devuélvelo a atención. El informe individual se descarga desde el detalle. El informe agregado está en **Panel**.

## Roles y permisos

| Rol | Alcance principal |
| --- | --- |
| Reportante | Registra casos, consulta los propios y adjunta evidencias. |
| Responsable | Además consulta los casos asignados, inicia la atención, registra avances y resuelve. |
| Dirección Administrativa | Consulta el conjunto, asigna y reasigna, reclasifica, devuelve, cancela o cierra casos. Gestiona los catálogos. |
| Administrador | Gestiona cuentas y catálogos, consulta los casos, el panel y la auditoría. |

Las [reglas de cada rol](apps/accounts/roles.py) se combinan si una cuenta tiene varios roles. La cuenta de superusuario permite configurar la instalación. Para el trabajo diario usa cuentas con los permisos necesarios.

## Decisiones técnicas

- **Concurrencia.** La [generación de folios](apps/incidents/services.py) y los [cambios de estado](apps/incidents/lifecycle.py) usan transacciones. Antes de aplicar una transición se comprueban el estado y el responsable esperados.
- **Visibilidad.** Los [selectores](apps/incidents/selectors.py) limitan el conjunto de casos antes de aplicar filtros. El servidor comprueba los permisos de consulta de fotos e [informes PDF](apps/incidents/pdf_reports.py).
- **Evidencias.** El [procesamiento de imágenes](apps/incidents/validators.py) admite JPEG, PNG, HEIC/HEIF y WebP. Por defecto limita la entrada a 5 MiB y 25 megapíxeles. Los archivos se sirven mediante vistas protegidas.
- **Indicadores.** El [panel](apps/incidents/dashboard.py) agrupa por fecha de reporte en horario de Ciudad de México y muestra el estado actual. Una incidencia resuelta sigue activa hasta su cierre. Las gráficas tienen tablas equivalentes.

## Pruebas

Con los servicios activos, ejecuta los siguientes comandos en la instalación local.

```sh
docker compose exec web python manage.py check
docker compose exec web python manage.py makemigrations --check --dry-run
docker compose exec web python manage.py test --settings=config.settings.test
```

Django crea una base temporal para las pruebas. La suite cubre permisos, integridad de catálogos, migraciones, reportes, procesamiento de fotografías, auditoría y operaciones concurrentes. El entorno requiere PostgreSQL con configuración regional Unicode para distinguir correctamente las variantes de mayúsculas con acentos.

Los recursos de Bootstrap y Chart.js se sirven localmente. Sus avisos de licencia se conservan en [Bootstrap](static/vendor/bootstrap/LICENSE) y [Chart.js](static/vendor/chartjs/LICENSE.md).
