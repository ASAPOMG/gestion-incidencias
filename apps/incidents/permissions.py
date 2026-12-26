from .selectors import incidents_visible_to


def user_can_view_incident(user, incident):
    return incidents_visible_to(user).filter(pk=incident.pk).exists()
