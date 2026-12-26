from contextvars import ContextVar


_current_actor = ContextVar("audit_actor", default=None)


def set_current_actor(user):
    return _current_actor.set(user if getattr(user, "is_authenticated", False) else None)


def reset_current_actor(token):
    _current_actor.reset(token)


def get_current_actor():
    return _current_actor.get()
