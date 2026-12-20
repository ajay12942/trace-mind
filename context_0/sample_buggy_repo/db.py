"""Fake database layer. This is where the crash actually happens."""


def fetch_profile(user_id):
    # BUG: user_id arrives as None, so "+ user_id" blows up with a TypeError.
    query = "SELECT * FROM users WHERE id = " + user_id
    return run_query(query)


def run_query(query):
    # Pretend this talks to a database.
    return {"query": query, "rows": []}
