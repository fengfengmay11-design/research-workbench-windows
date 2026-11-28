"""Device-local adapter settings."""

def settings(store, ident):
    with store.lock:
        return next((row for row in store.rows("setting") if row["id"] == ident), {"id": ident})
