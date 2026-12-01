"""Private records with explicit, purpose-specific projection."""

from typing import NoReturn, SupportsIndex


class _OpaqueRecord:
    """Require explicit access to record contents and reject generic serialization."""

    __slots__ = ()

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("Contract records are read-only.")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError("Contract records are read-only.")

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"

    def __getstate__(self) -> NoReturn:
        raise TypeError("Contract records require an explicit serializer.")

    def __reduce__(self) -> NoReturn:
        self.__getstate__()

    def __reduce_ex__(self, protocol: SupportsIndex) -> NoReturn:
        self.__getstate__()
