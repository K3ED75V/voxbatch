"""Credenciales opcionales en el llavero protegido del sistema."""

SERVICE = "VoxBatch"
ACCOUNT = "OpenAI API"


class CredentialError(RuntimeError):
    pass


def _backend():
    try:
        import keyring
        backend = keyring.get_keyring()
        # No se usan llaveros de texto plano ni backends alternativos.
        module = type(backend).__module__
        if module == "keyring.backends.chainer":
            allowed = [b for b in backend.backends if _trusted(b)]
            if allowed:
                return allowed[0]
        elif _trusted(backend):
            return backend
    except Exception:
        pass
    raise CredentialError("No hay un llavero seguro disponible. Usa la clave en memoria o OPENAI_API_KEY.")


def _trusted(backend):
    module = type(backend).__module__
    return module in {
        "keyring.backends.macOS", "keyring.backends.Windows",
        "keyring.backends.SecretService", "keyring.backends.kwallet",
    }


def load_key():
    try:
        return _backend().get_password(SERVICE, ACCOUNT) or ""
    except CredentialError:
        raise
    except Exception:
        raise CredentialError("No se pudo acceder al llavero del sistema.") from None


def save_key(value):
    value = value.strip()
    if not value:
        raise CredentialError("Introduce una clave de API antes de guardarla.")
    try:
        _backend().set_password(SERVICE, ACCOUNT, value)
    except CredentialError:
        raise
    except Exception:
        raise CredentialError("No se pudo guardar la clave en el llavero.") from None


def forget_key():
    try:
        backend = _backend()
        if backend.get_password(SERVICE, ACCOUNT):
            backend.delete_password(SERVICE, ACCOUNT)
    except CredentialError:
        raise
    except Exception:
        raise CredentialError("No se pudo eliminar la clave del llavero.") from None
