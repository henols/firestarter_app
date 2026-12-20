"""The configuration a `Session` gives the operators.

`ConfigManager` is one object per process, and the serial layer reads the
port from it. Two sessions on two ports must not see each other's port, and a
library call must not write `config.json` by surprise. `SessionConfig` keeps
the port for one session and passes every other key to the shared
`ConfigManager`.
"""

from __future__ import annotations

from typing import Any

from firestarter.config import ConfigManager

_PORT = "port"


class SessionConfig(ConfigManager):
    """A `ConfigManager` with its own port.

    - `port` given: only that port is used (`is_transient("port")` is true,
      so the serial layer probes no other port) and it is never saved.
    - No `port`: the saved port is a hint, and the port that answers is kept
      for the rest of the session. It is saved to `config.json` only when
      `persist_port` is true.
    """

    def __new__(cls, *args: Any, **kwargs: Any) -> SessionConfig:
        # ConfigManager.__new__ returns the shared instance; this is not one.
        return object.__new__(cls)

    def __init__(
        self,
        base: ConfigManager,
        port: str | None = None,
        persist_port: bool = False,
    ) -> None:
        self._base = base
        self._port = port
        self._found_port: str | None = None
        self._persist_port = persist_port

    @property
    def port(self) -> str | None:
        """The port of the session: the one given, else the one that answered."""
        return self._port or self._found_port

    def get_value(self, key: str, default: Any = None) -> Any:
        if key == _PORT:
            return self.port or self._base.get_value(_PORT, default)
        return self._base.get_value(key, default)

    def set_value(self, key: str, value: Any, persist: bool = True) -> None:
        if key == _PORT:
            self.remember_port(value)
            return
        self._base.set_value(key, value, persist=persist)

    def remember_port(self, port_name: str) -> None:
        if self._port:
            return
        self._found_port = port_name
        if self._persist_port and port_name:
            self._base.remember_port(port_name)

    def is_transient(self, key: str) -> bool:
        if key == _PORT:
            return self._port is not None
        return self._base.is_transient(key)

    def remove_key(self, key: str) -> None:
        if key == _PORT:
            self._found_port = None
            return
        self._base.remove_key(key)

    def list_all(self) -> dict[str, Any]:
        values: dict[str, Any] = dict(self._base.list_all())
        if self.port:
            values[_PORT] = self.port
        return values
