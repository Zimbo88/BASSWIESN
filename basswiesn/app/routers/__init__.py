"""Load endpoints on demand; importing shared route helpers must stay passive."""
from importlib import import_module
from types import ModuleType

__all__ = ["api", "catalogs", "cloud", "debug"]


def __getattr__(name: str) -> ModuleType:
    if name not in __all__:
        raise AttributeError(name)
    return import_module(f".{name}", __name__)
