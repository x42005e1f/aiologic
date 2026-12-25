#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2024 Ilya Egorov <0x42005e1f@gmail.com>
# SPDX-License-Identifier: ISC

from __future__ import annotations

import os

from collections.abc import Iterable, MutableSet
from itertools import count
from typing import TYPE_CHECKING, Any, Final, TypeVar, overload

from ._flags import Flag
from .lowlevel import (
    ThreadOnceLock,
    async_checkpoint,
    create_async_event,
    create_green_event,
    green_checkpoint,
    lazydeque,
)
from .meta import DEFAULT, MISSING, DefaultType, MissingType, copies, generator

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Self

try:
    from sys import _is_gil_enabled
except ImportError:
    __GIL_ENABLED: Final[bool] = True
else:
    __GIL_ENABLED: Final[bool] = _is_gil_enabled()

_PERFECT_FAIRNESS_ENABLED: Final[bool] = bool(
    os.getenv(
        "AIOLOGIC_PERFECT_FAIRNESS",
        "1" if __GIL_ENABLED else "",
    )
)

_USE_ONCELOCK: Final[bool] = _PERFECT_FAIRNESS_ENABLED and not __GIL_ENABLED
_USE_ONCELOCK_FORCED: Final[bool] = not __GIL_ENABLED
_I = TypeVar("_I")


class Event:
    __slots__ = (
        "__weakref__",
        "_is_unset",
        "_waiters",
    )

    def __new__(cls, /) -> Self:
        self = object.__new__(cls)

        self._is_unset = True
        self._waiters = lazydeque()

        return self

    def __getnewargs__(self, /) -> tuple[Any, ...]:
        return ()

    def __getstate__(self, /) -> None:
        return None

    def __copy__(self, /) -> Self:
        return self.__class__()

    def __repr__(self, /) -> str:
        cls = self.__class__
        cls_repr = f"{cls.__module__}.{cls.__qualname__}"

        object_repr = f"{cls_repr}()"

        if not self._is_unset:
            extra = "set"
        else:
            extra = f"unset, waiting={len(self._waiters)}"

        return f"<{object_repr} at {id(self):#x} [{extra}]>"

    def __bool__(self, /) -> bool:
        return not self._is_unset

    async def __await(self, /, timeout: float | None = None) -> bool:
        if not self._is_unset:
            await async_checkpoint()

            self._wakeup()

            return True

        self._waiters.append(
            event := create_async_event(locking=_USE_ONCELOCK)
        )

        if not self._is_unset:
            if event.set():
                try:
                    self._waiters.remove(event)
                except ValueError:
                    pass

        success = False

        try:
            success = await event.with_(timeout)
        finally:
            if not success:
                if event.cancelled():
                    try:
                        self._waiters.remove(event)
                    except ValueError:
                        pass

        if success:
            self._wakeup()

        return success

    @generator
    @copies(__await)
    async def __await__(self, /, timeout: float | None = None) -> bool:
        return await self.__await(timeout)

    @copies(__await)
    async def with_(self, /, timeout: float | None = None) -> bool:
        return await self.__await(timeout)

    def wait(self, /, timeout: float | None = None) -> bool:
        if not self._is_unset:
            green_checkpoint()

            self._wakeup()

            return True

        self._waiters.append(
            event := create_green_event(locking=_USE_ONCELOCK)
        )

        if not self._is_unset:
            if event.set():
                try:
                    self._waiters.remove(event)
                except ValueError:
                    pass

        success = False

        try:
            success = event.wait(timeout)
        finally:
            if not success:
                if event.cancelled():
                    try:
                        self._waiters.remove(event)
                    except ValueError:
                        pass

        if success:
            self._wakeup()

        return success

    def set(self, /) -> None:
        self._is_unset = False
        self._wakeup()

    def is_set(self, /) -> bool:
        return not self._is_unset

    def _wakeup(self, /) -> None:
        waiters = self._waiters

        while waiters:
            try:
                if _PERFECT_FAIRNESS_ENABLED:
                    event = waiters[0]
                else:
                    event = waiters.popleft()
            except IndexError:
                break
            else:
                remove = event.set()

                if _PERFECT_FAIRNESS_ENABLED:
                    try:
                        if remove or waiters[0] is event:
                            if _USE_ONCELOCK:
                                ThreadOnceLock.acquire(event)
                                try:
                                    if waiters[0] is event:
                                        waiters.remove(event)
                                finally:
                                    ThreadOnceLock.release(event)
                            else:
                                waiters.remove(event)
                    except ValueError:
                        continue
                    except IndexError:
                        break

    @property
    def waiting(self, /) -> int:
        return len(self._waiters)


class REvent(Event):
    __slots__ = ("_timer",)

    def __new__(cls, /) -> Self:
        self = object.__new__(cls)

        self._is_unset = Flag()
        self._is_unset.set()

        self._timer = count().__next__
        self._waiters = lazydeque()

        return self

    async def __await(self, /, timeout: float | None = None) -> bool:
        if not self._is_unset:
            await async_checkpoint()

            self._wakeup()

            return True

        self._waiters.append(
            token := [
                event := create_async_event(locking=_USE_ONCELOCK_FORCED),
                marker := self._is_unset.get(default_factory=object),
                self._timer(),
                None,
            ]
        )

        if self._is_unset.get(None) is not marker:
            if event.set():
                try:
                    self._waiters.remove(token)
                except ValueError:
                    pass

        success = False

        try:
            success = await event.with_(timeout)
        finally:
            if not success:
                if event.cancelled():
                    try:
                        self._waiters.remove(token)
                    except ValueError:
                        pass

        if success:
            self._wakeup(token[3])

        return success

    @generator
    @copies(__await)
    async def __await__(self, /, timeout: float | None = None) -> bool:
        return await self.__await(timeout)

    @copies(__await)
    async def with_(self, /, timeout: float | None = None) -> bool:
        return await self.__await(timeout)

    def wait(self, /, timeout: float | None = None) -> bool:
        if not self._is_unset:
            green_checkpoint()

            self._wakeup()

            return True

        self._waiters.append(
            token := [
                event := create_green_event(locking=_USE_ONCELOCK_FORCED),
                marker := self._is_unset.get(default_factory=object),
                self._timer(),
                None,
            ]
        )

        if self._is_unset.get(None) is not marker:
            if event.set():
                try:
                    self._waiters.remove(token)
                except ValueError:
                    pass

        success = False

        try:
            success = event.wait(timeout)
        finally:
            if not success:
                if event.cancelled():
                    try:
                        self._waiters.remove(token)
                    except ValueError:
                        pass

        if success:
            self._wakeup(token[3])

        return success

    def clear(self, /) -> None:
        self._is_unset.set()

    def set(self, /) -> None:
        self._is_unset.clear()
        self._wakeup()

    def _wakeup(self, /, deadline: float | None = None) -> None:
        waiters = self._waiters

        while waiters:
            try:
                token = waiters[0]
            except IndexError:
                break
            else:
                event, marker, time, _ = token

                if deadline is None:
                    deadline = self._timer()

                if time > deadline:
                    break

                if self._is_unset.get(None) is marker:
                    break

                token[3] = deadline

                remove = event.set()

                try:
                    if remove or waiters[0] is token:
                        if _USE_ONCELOCK_FORCED:
                            ThreadOnceLock.acquire(event)
                            try:
                                if waiters[0] is token:
                                    waiters.remove(token)
                            finally:
                                ThreadOnceLock.release(event)
                        else:
                            waiters.remove(token)
                except ValueError:
                    continue
                except IndexError:
                    break


class CountdownEvent:
    __slots__ = (
        "__weakref__",
        "_initial_value",
        "_is_unset",
        "_timer",
        "_waiters",
    )

    def __new__(cls, /, initial_value: int | DefaultType = DEFAULT) -> Self:
        if initial_value is DEFAULT:
            initial_value = 0
        elif initial_value < 0:
            msg = "initial_value must be >= 0"
            raise ValueError(msg)

        self = object.__new__(cls)

        self._initial_value = initial_value

        self._is_unset = [object()] * initial_value
        self._timer = count().__next__
        self._waiters = lazydeque()

        return self

    def __getnewargs__(self, /) -> tuple[Any, ...]:
        initial_value = self._initial_value

        if initial_value != 0:
            return (initial_value,)

        return ()

    def __getstate__(self, /) -> None:
        return None

    def __copy__(self, /) -> Self:
        return self.__class__(self._initial_value)

    def __repr__(self, /) -> str:
        cls = self.__class__
        cls_repr = f"{cls.__module__}.{cls.__qualname__}"

        initial_value = self._initial_value

        if initial_value == 0:
            object_repr = f"{cls_repr}()"
        else:
            object_repr = f"{cls_repr}({initial_value!r})"

        value = len(self._is_unset)

        if value == 0:
            extra = f"value={value}"
        else:
            extra = f"value={value}, waiting={len(self._waiters)}"

        return f"<{object_repr} at {id(self):#x} [{extra}]>"

    def __bool__(self, /) -> bool:
        return not self._is_unset

    async def __await(self, /, timeout: float | None = None) -> bool:
        if not self._is_unset:
            await async_checkpoint()

            self._wakeup()

            return True

        self._waiters.append(
            token := [
                event := create_async_event(locking=_USE_ONCELOCK_FORCED),
                marker := self._get(default_factory=object),
                self._timer(),
                None,
            ]
        )

        if self._get(None) is not marker:
            if event.set():
                try:
                    self._waiters.remove(token)
                except ValueError:
                    pass

        success = False

        try:
            success = await event.with_(timeout)
        finally:
            if not success:
                if event.cancelled():
                    try:
                        self._waiters.remove(token)
                    except ValueError:
                        pass

        if success:
            self._wakeup(token[3])

        return success

    @generator
    @copies(__await)
    async def __await__(self, /, timeout: float | None = None) -> bool:
        return await self.__await(timeout)

    @copies(__await)
    async def with_(self, /, timeout: float | None = None) -> bool:
        return await self.__await(timeout)

    def wait(self, /, timeout: float | None = None) -> bool:
        if not self._is_unset:
            green_checkpoint()

            self._wakeup()

            return True

        self._waiters.append(
            token := [
                event := create_green_event(locking=_USE_ONCELOCK_FORCED),
                marker := self._get(default_factory=object),
                self._timer(),
                None,
            ]
        )

        if self._get(None) is not marker:
            if event.set():
                try:
                    self._waiters.remove(token)
                except ValueError:
                    pass

        success = False

        try:
            success = event.wait(timeout)
        finally:
            if not success:
                if event.cancelled():
                    try:
                        self._waiters.remove(token)
                    except ValueError:
                        pass

        if success:
            self._wakeup(token[3])

        return success

    def up(self, /, count: int = 1) -> None:
        if count == 1:
            self._is_unset.append(object())
        else:
            self._is_unset.extend([object()] * count)

    def down(self, /) -> None:
        try:
            self._is_unset.pop()
        except IndexError:
            msg = "down() called too many times"
            raise RuntimeError(msg) from None

        self._wakeup()

    def clear(self, /) -> None:
        self._is_unset.clear()
        self._wakeup()

    @overload
    def _get(
        self,
        /,
        default: object = MISSING,
        *,
        default_factory: MissingType = MISSING,
    ) -> object: ...
    @overload
    def _get(
        self,
        /,
        default: MissingType = MISSING,
        *,
        default_factory: Callable[[], object],
    ) -> object: ...
    def _get(self, /, default=MISSING, *, default_factory=MISSING):
        if self._is_unset:
            try:
                return self._is_unset[0]
            except IndexError:
                pass

        if default is not MISSING:
            return default

        if default_factory is not MISSING:
            return default_factory()

        raise LookupError(self)

    def _wakeup(self, /, deadline: float | None = None) -> None:
        waiters = self._waiters

        while waiters:
            try:
                token = waiters[0]
            except IndexError:
                break
            else:
                event, marker, time, _ = token

                if deadline is None:
                    deadline = self._timer()

                if time > deadline:
                    break

                if self._get(None) is marker:
                    break

                token[3] = deadline

                remove = event.set()

                try:
                    if remove or waiters[0] is token:
                        if _USE_ONCELOCK_FORCED:
                            ThreadOnceLock.acquire(event)
                            try:
                                if waiters[0] is token:
                                    waiters.remove(token)
                            finally:
                                ThreadOnceLock.release(event)
                        else:
                            waiters.remove(token)
                except ValueError:
                    continue
                except IndexError:
                    break

    @property
    def initial_value(self, /) -> int:
        return self._initial_value

    @property
    def value(self, /) -> int:
        return len(self._is_unset)

    @property
    def waiting(self, /) -> int:
        return len(self._waiters)


class EventSet(MutableSet[_I]):
    __slots__ = (
        "__weakref__",
        "_initial_set",
        "_is_unset",
        "_timer",
        "_waiters",
    )

    def __new__(cls, /, values: Iterable[_I] | DefaultType = DEFAULT):
        if values is DEFAULT:
            values = ()

        # Vizonex: Should there be a ValueError for empty
        # iterables or is this ok?

        self = object.__new__(cls)
        self._initial_set = set(values)
        self._is_unset = [object()] * len(self._initial_set)
        self._timer = count().__next__()
        self._waiters = lazydeque()

        return self

    def __getnewargs__(self, /) -> tuple[set[_I], ...]:
        initial_set = self._initial_set

        if initial_set:
            return (initial_set,)
        return ()

    def __getstate__(self, /) -> None:
        return None

    def __copy__(self, /) -> Self:
        return self.__class__(self._initial_set)

    def __repr__(self, /) -> str:
        cls = self.__class__
        cls_repr = f"{cls.__module__}.{cls.__qualname__}"

        initial_set = self._initial_set

        if not initial_set:
            object_repr = f"{cls_repr}()"
        else:
            object_repr = f"{cls_repr}({initial_set!r})"

        value = len(self._is_unset)

        if value == 0:
            extra = f"value={value}"
        else:
            extra = f"value={value}, waiting={len(self._waiters)}"

        return f"<{object_repr} at {id(self):#x} [{extra}]>"

    # Should __bool__ be responsible for set empty or vice versa?
    # I'm a little confused here
    # def __bool__(self, /) -> bool:
    #     return not self._is_unset

    async def __await(self, /, timeout: float | None = None) -> bool:
        if not self._is_unset:
            await async_checkpoint()

            self._wakeup()

            return True

        self._waiters.append(
            token := [
                event := create_async_event(locking=_USE_ONCELOCK_FORCED),
                marker := self._get(default_factory=object),
                self._timer(),
                None,
            ]
        )

        if self._get(None) is not marker:
            if event.set():
                try:
                    self._waiters.remove(token)
                except ValueError:
                    pass

        success = False

        try:
            success = await event.with_(timeout)
        finally:
            if not success:
                if event.cancelled():
                    try:
                        self._waiters.remove(token)
                    except ValueError:
                        pass

        if success:
            self._wakeup(token[3])

        return success

    @generator
    @copies(__await)
    async def __await__(self, /, timeout: float | None = None) -> bool:
        return await self.__await(timeout)

    @copies(__await)
    async def with_(self, /, timeout: float | None = None) -> bool:
        return await self.__await(timeout)

    def wait(self, /, timeout: float | None = None) -> bool:
        if not self._is_unset:
            green_checkpoint()

            self._wakeup()

            return True

        self._waiters.append(
            token := [
                event := create_green_event(locking=_USE_ONCELOCK_FORCED),
                marker := self._get(default_factory=object),
                self._timer(),
                None,
            ]
        )

        if self._get(None) is not marker:
            if event.set():
                try:
                    self._waiters.remove(token)
                except ValueError:
                    pass

        success = False

        try:
            success = event.wait(timeout)
        finally:
            if not success:
                if event.cancelled():
                    try:
                        self._waiters.remove(token)
                    except ValueError:
                        pass

        if success:
            self._wakeup(token[3])

        return success

    # Set functions

    def add(self, value: _I) -> None:
        if value not in self._initial_set:
            self._is_unset.append(object())
            self._initial_set.add(value)

    def discard(self, value: _I) -> None:
        if value in self._initial_set:
            # Question: Is this acceptable or should RuntimeError
            # be raised like how CountdownEvent does it?
            if self._is_unset:
                self._is_unset.pop()
            self._initial_set.discard(value)
            self._wakeup()

    def remove(self, value: _I) -> None:
        # faster if remove is implemented, saves a few steps.
        if value in self._initial_set:
            if self._is_unset:
                self._is_unset.pop()
            self._initial_set.discard(value)
            self._wakeup()
        else:
            raise KeyError(value)

    def clear(self) -> None:
        self._is_unset.clear()
        self._initial_set.clear()
        self._wakeup()

    @overload
    def _get(
        self,
        /,
        default: object = MISSING,
        *,
        default_factory: MissingType = MISSING,
    ) -> object: ...
    @overload
    def _get(
        self,
        /,
        default: MissingType = MISSING,
        *,
        default_factory: Callable[[], object],
    ) -> object: ...
    def _get(self, /, default=MISSING, *, default_factory=MISSING):
        if self._is_unset:
            try:
                return self._is_unset[0]
            except IndexError:
                pass

        if default is not MISSING:
            return default

        if default_factory is not MISSING:
            return default_factory()

        raise LookupError(self)

    def _wakeup(self, /, deadline: float | None = None) -> None:
        waiters = self._waiters

        while waiters:
            try:
                token = waiters[0]
            except IndexError:
                break
            else:
                event, marker, time, _ = token

                if deadline is None:
                    deadline = self._timer()

                if time > deadline:
                    break

                if self._get(None) is marker:
                    break

                token[3] = deadline

                remove = event.set()

                try:
                    if remove or waiters[0] is token:
                        if _USE_ONCELOCK_FORCED:
                            ThreadOnceLock.acquire(event)
                            try:
                                if waiters[0] is token:
                                    waiters.remove(token)
                            finally:
                                ThreadOnceLock.release(event)
                        else:
                            waiters.remove(token)
                except ValueError:
                    continue
                except IndexError:
                    break

    @property
    def initial_set(self, /) -> set[_I]:
        return self._initial_set

    @property
    def value(self, /) -> int:
        return len(self._is_unset)

    @property
    def waiting(self, /) -> int:
        return len(self._waiters)

    def __hash__(self) -> int:
        # a little faster when implemented
        return hash(self._initial_set)
