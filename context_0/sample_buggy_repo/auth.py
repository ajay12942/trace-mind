"""Fake auth layer. Looks innocent, but passes None downstream."""

from db import fetch_profile


def login_user(username):
    # BUG SOURCE: we never resolve the username to a real id,
    # so we hand None straight to the database layer.
    user_id = resolve_user_id(username)
    return fetch_profile(user_id)


def resolve_user_id(username):
    # Pretend lookup that always misses and returns None.
    return None
