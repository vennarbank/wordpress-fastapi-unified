from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Callable
from typing import Any


class HookRegistry:
    """Minimal WordPress-compatible action and filter registry with priority ordering."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._actions: dict[str, list[tuple[int, int, Callable[..., Any]]]] = defaultdict(list)
        self._filters: dict[str, list[tuple[int, int, Callable[..., Any]]]] = defaultdict(list)
        self._seq = 0

    def add_action(self, hook: str, callback: Callable[..., Any], priority: int = 10) -> None:
        with self._lock:
            self._seq += 1
            self._actions[hook].append((priority, self._seq, callback))
            self._actions[hook].sort(key=lambda item: (item[0], item[1]))

    def do_action(self, hook: str, *args: Any, **kwargs: Any) -> None:
        with self._lock:
            callbacks = [cb for _, _, cb in self._actions.get(hook, ())]
        for cb in callbacks:
            cb(*args, **kwargs)

    def add_filter(self, hook: str, callback: Callable[..., Any], priority: int = 10) -> None:
        with self._lock:
            self._seq += 1
            self._filters[hook].append((priority, self._seq, callback))
            self._filters[hook].sort(key=lambda item: (item[0], item[1]))

    def apply_filters(self, hook: str, value: Any, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            callbacks = [cb for _, _, cb in self._filters.get(hook, ())]
        for cb in callbacks:
            value = cb(value, *args, **kwargs)
        return value

    def clear(self) -> None:
        with self._lock:
            self._actions.clear()
            self._filters.clear()


hooks = HookRegistry()

add_action = hooks.add_action
do_action = hooks.do_action
add_filter = hooks.add_filter
apply_filters = hooks.apply_filters
