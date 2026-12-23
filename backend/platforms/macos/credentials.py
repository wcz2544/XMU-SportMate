"""Apple Keychain storage through its native Security framework."""
import json


def keychain():
    from keyring.backends.macOS import Keyring
    return Keyring()


def read(store, service, account):
    value = store.get_password(service, account)
    return json.loads(value) if value else None


def write(store, service, account, value):
    encoded = json.dumps(value)
    if store.get_password(service, account) != encoded:
        store.set_password(service, account, encoded)


def clear(store, service, account):
    if store.get_password(service, account) is not None:
        store.delete_password(service, account)
