#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2026 Ilya Egorov <0x42005e1f@gmail.com>
# SPDX-License-Identifier: ISC

from __future__ import annotations

import sys

from typing import TYPE_CHECKING, overload

if TYPE_CHECKING:
    from types import MappingProxyType
    from typing import Any, Literal, TypeAlias, TypeGuard, TypeVar

if sys.version_info >= (3, 15):  # PEP 661
    from builtins import sentinel
else:  # typing-extensions>=4.16.0
    from typing_extensions import sentinel

if TYPE_CHECKING:
    _T = TypeVar("_T")
    _TypeT = TypeVar("_TypeT", bound=type)
    _D = TypeVar("_D")

    _ClassInfo: TypeAlias = type | tuple["_ClassInfo", ...]

if "_MISSING" not in globals():
    _MISSING = sentinel("_MISSING")
if "_NOTHING" not in globals():
    _NOTHING = sentinel("_NOTHING")

_IS_PYPY = sys.implementation.name == "pypy"

# Direct calls to C-level descriptors of standard types are generally expected
# to be safe, since Python-level subclasses are ABI-compatible as-is, and
# C-level subclasses typically include the object structure of the parent class
# into their own (and thus, the pointers resolve to the exact same fields). A
# well-known exception is Nuitka, whose types intentionally pretend to be
# subclasses of non-inheritable standard types since 0.7: for example,
# `Nuitka_Function_Type` sets `tp_base` to `&PyFunction_Type` during
# initialization, but `Nuitka_FunctionObject` is not ABI-compatible with
# `PyFunctionObject`; to make the object work as expected, it simply overrides
# all parent attributes and members. If you try to use a descriptor (or even a
# method) of the parent `types.FunctionType` for a compiled function object, it
# may result in an invalid address access, and either the interpreter will
# crash with a segmentation fault, or unexpected behavior will occur (a wrong
# object is returned, a weird side effect occurs, etc.). Fortunately, there are
# currently no known instances of similar hacks for metaclasses (and tuples,
# strings), so we can expect that the members below are always safe for
# correctly implemented types (but see python/cpython#84351).

_pytype_getmro_static = vars(type)["__mro__"].__get__
_pytype_getvars_static = vars(type)["__dict__"].__get__
_pytype_getmodulename_static = vars(type)["__module__"].__get__
_pytype_getqualname_static = vars(type)["__qualname__"].__get__
_pytype_getname_static = vars(type)["__name__"].__get__

_pytype_setmodulename_static = vars(type)["__module__"].__set__
_pytype_setqualname_static = vars(type)["__qualname__"].__set__
_pytype_setname_static = vars(type)["__name__"].__set__

_pytype_repr_static = type.__repr__
_pytuple_iter_static = tuple.__iter__  # subclass of `tuple` -> iter of `tuple`
_pystr_tostring_static = str.__str__  # subclass of `str` -> `str`
_pystr_ensurestr_static = "".__add__  # subclass of `str` -> `str`
_pystr_prependdot_static = ".".__add__


def _issubclass_static_with_mro(cls, class_or_tuple, mro, /):
    # A small thought experiment. There are two methods for checking for
    # subclasses: via the MRO (see `PyType_IsSubtype()`) and via the flags (see
    # `PyType_FastSubclass()`). When we change the MRO, we can omit bases, but
    # we cannot add ones that have an unsuitable layout, and the flags are not
    # updated by operations on the MRO. Therefore, the set of positives from
    # the former is always a subset of positives from the latter.
    #
    # On CPython (the behavior on PyPy is slightly different, but does not
    # change the conclusions below), descriptor objects generally check the
    # instance's type using the MRO, while C-implemented methods check their
    # arguments using the flags for built-in types, but there is a nuance.
    # First, `descr.__get__()` uses `PyObject_TypeCheck()`, which also includes
    # the exact type check (the equivalent of `cls is class_or_tuple`) and is
    # therefore immune to the omission of the expected type from its own MRO
    # (not so important for built-in types, since they are immutable anyway,
    # but it affects, for example, user-defined slots in Python-level classes).
    # Second, historically (with no clear reason), the `__call__()` method of
    # wrapper descriptor objects uses `_PyObject_RealIsSubclass()`, which is
    # effectively equivalent to simply `PyType_IsSubtype()` (since both
    # arguments passed are always types by flags), and it, of course, does not
    # include the exact check.
    #
    # As we do not know exactly how the user will use our function, we prefer
    # the strictest form of checking: `PyType_IsSubtype()`-like (via the MRO
    # without the exact check). For passive introspection, false negatives are
    # preferable to false positives, and we already ignore pseudo-classes
    # (arbitrary objects providing the `__bases__` attribute), virtual
    # subclasses (the `type.__instancecheck__()` and `type.__subclasscheck__()`
    # methods), and the `__class__` attribute, all of which are handled by the
    # built-in `issubclass()` and `isinstance()` functions.

    if type(class_or_tuple) is not tuple:  # a fast check
        try:
            _pytype_getmro_static(class_or_tuple)
        except TypeError:  # not a class
            pass
        else:
            return any(base is class_or_tuple for base in mro)

    try:
        it = _pytuple_iter_static(class_or_tuple)
    except TypeError:
        msg = "the second argument must be a class or a tuple of classes"
        raise TypeError(msg) from None

    return any(_issubclass_static_with_mro(cls, info, mro) for info in it)


@overload
def issubclass_static(
    cls: type,
    class_or_tuple: _TypeT,
    /,
) -> TypeGuard[_TypeT]: ...
@overload
def issubclass_static(cls: type, class_or_tuple: _ClassInfo, /) -> bool: ...
def issubclass_static(cls, class_or_tuple, /):
    try:
        mro = _pytype_getmro_static(cls)
    except TypeError:
        msg = "the first argument must be a class"
        raise TypeError(msg) from None

    return _issubclass_static_with_mro(cls, class_or_tuple, mro)


@overload
def isinstance_static(
    obj: object,
    class_or_tuple: type[_T],
    /,
) -> TypeGuard[_T]: ...
@overload
def isinstance_static(obj: object, class_or_tuple: _ClassInfo, /) -> bool: ...
def isinstance_static(obj, class_or_tuple, /):
    cls = type(obj)

    # The MRO of `type(cls)` can be changed in such a way that `cls` is no
    # longer treated as an instance of `type` and, as a result, cannot be used
    # with `type` descriptors and methods on CPython, but can still be present
    # in the MRO of another `type` instance and work for the interpreter (see
    # x42005e1f/aiologic#49 for examples; this same reference also applies to
    # the entire module).
    try:
        mro = _pytype_getmro_static(cls)
    except TypeError:
        msg = "the first argument's type is not a class"
        raise TypeError(msg) from None

    return _issubclass_static_with_mro(cls, class_or_tuple, mro)


def ensurestr_static(obj: str, /) -> str:
    # `_pystr_tostring_static()`, being a wrapper descriptor, checks the type
    # using the MRO (a subset of positives), while `_pystr_ensurestr_static()`
    # checks the type using the flags (the full set of positives). However, the
    # latter always allocates a new string object on PyPy (whereas on CPython,
    # neither ever allocates a new string if an exact string is passed), so we
    # have to have both on PyPy to improve performance in the case of exact
    # strings.
    if _IS_PYPY:
        try:
            return _pystr_tostring_static(obj)
        except TypeError:
            pass

    try:
        obj = _pystr_ensurestr_static(obj)
    except TypeError:  # not a string (CPython's quirk)
        obj = NotImplemented
    if obj is NotImplemented:
        msg = "the first argument must be a string"
        raise TypeError(msg)

    return obj


def getmro_static(owner: type, /) -> tuple[type, ...]:
    try:
        return _pytype_getmro_static(owner)
    except TypeError:
        msg = "the first argument must be a class"
        raise TypeError(msg) from None


def getvars_static(owner: type, /) -> MappingProxyType[str, Any]:
    try:
        return _pytype_getvars_static(owner)
    except TypeError:
        msg = "the first argument must be a class"
        raise TypeError(msg) from None


def getabsname_static(owner: type, /) -> str:
    try:
        owner_repr = _pytype_repr_static(owner)
    except TypeError:
        msg = "the first argument must be a class"
        raise TypeError(msg) from None

    # As a general rule, we should not rely on specific formatting behavior,
    # but we have to do so here to account for edge cases (such as the one
    # described below), and this is also one of the most efficient
    # implementations (excluding the asserts).
    assert owner_repr.startswith("<class '")
    assert owner_repr.endswith("'>")
    return owner_repr[8:-2]


@overload
def getmodulename_static(
    owner: type,
    /,
    *,
    ensure_str: Literal[False],
) -> Any | None: ...
@overload
def getmodulename_static(
    owner: type,
    /,
    *,
    ensure_str: Literal[True] = True,
) -> str | None: ...
def getmodulename_static(owner, /, *, ensure_str=True):
    try:
        owner_modulename = _pytype_getmodulename_static(owner)
    except TypeError:
        msg = "the first argument must be a class"
        raise TypeError(msg) from None
    except AttributeError:  # python/cpython#120857
        pass
    else:
        if ensure_str:
            try:
                return ensurestr_static(owner_modulename)
            except TypeError:  # not a string
                pass
        else:
            return owner_modulename

    # Cython uses a trick to provide module names via descriptors: a class
    # member resolves access to the object's attribute, while a metaclass
    # member resolves access to the class's attribute, and thus neither of them
    # is actually a string statically. The only reason why the class (and
    # metaclass) representation contains the module name rather than just the
    # qualified name is that the fully qualified name is set as
    # `PyTypeObject.tp_name`, and it is this value that is used by the
    # `type.__repr__()` implementation (ignoring the qualified name) when
    # `__module__` is not a string. So, to support cythonized functions and
    # similar types, we have to extract the module name from the representation
    # (since there is no direct way to get that value in pure Python, and we
    # must not trigger unknown descriptors).
    owner_absname = getabsname_static(owner)
    suffix = _pystr_prependdot_static(_pytype_getqualname_static(owner))
    if owner_absname.endswith(suffix):
        return owner_absname[: -len(suffix)]

    return None


def getqualname_static(owner: type, /, *, ensure_str: bool = True) -> str:
    try:
        owner_qualname = _pytype_getqualname_static(owner)
    except TypeError:
        msg = "the first argument must be a class"
        raise TypeError(msg) from None

    if ensure_str:
        return ensurestr_static(owner_qualname)

    return owner_qualname


def getname_static(owner: type, /, *, ensure_str: bool = True) -> str:
    try:
        owner_name = _pytype_getname_static(owner)
    except TypeError:
        msg = "the first argument must be a class"
        raise TypeError(msg) from None

    if ensure_str:
        return ensurestr_static(owner_name)

    return owner_name


def setmodulename_static(owner: type, value: Any, /) -> None:
    try:
        _pytype_setmodulename_static(owner, value)
    except TypeError:
        try:
            _pytype_getmro_static(owner)
        except TypeError:
            msg = "the first argument must be a class"
        else:
            raise  # an immutable type or something else
        raise TypeError(msg) from None


def setqualname_static(owner: type, value: str, /) -> None:
    try:
        _pytype_setqualname_static(owner, value)
    except TypeError:
        try:
            _pytype_getmro_static(owner)
        except TypeError:
            msg = "the first argument must be a class"
        else:
            try:
                ensurestr_static(value)
            except TypeError:
                msg = "the second argument must be a string"
            else:
                raise  # an immutable type or something else
        raise TypeError(msg) from None


def setname_static(owner: type, value: str, /) -> None:
    try:
        _pytype_setname_static(owner, value)
    except TypeError:
        try:
            _pytype_getmro_static(owner)
        except TypeError:
            msg = "the first argument must be a class"
        else:
            try:
                ensurestr_static(value)
            except TypeError:
                msg = "the second argument must be a string"
            else:
                raise  # an immutable type or something else
        raise TypeError(msg) from None


def _lookup_static_noerror(owner, name, /, instance=None, *, after=_MISSING):
    # Note, the value of `owner.__mro__` is constructed via the `type.mro()`
    # method of the metaclass, and as such can be (almost) any non-empty tuple
    # of classes with a suitable layout when the method is overridden. As a
    # result, the `owner` may not be the first entry in its own MRO, or it may
    # appear more than once (or not at all). However, we do not (and probably
    # cannot) handle the latter correctly. In the member skipping algorithm,
    # forward traversal (right up to the first entry) may lead to descriptor
    # re-entries (and thus infinite recursion) for descriptors such as
    # `classonly` with no wrapped member, while backward traversal (right up to
    # the last entry) ignores unique intermediate members and has a worst-case
    # complexity of O(n^2) for the entire lookup. In the current version, the
    # non-strict former is preferred (performance in standard cases at the cost
    # of abandoning the "safe" but questionable behavior in cases of weird
    # metaclasses).
    #
    # Of course, the idea of taking into account edge cases that violate
    # "invariants" may seem strange, and the implementation might be considered
    # over-engineered, but I am convinced that this module (at least this
    # module) should be viable for any objects as long as ctypes and its
    # friends do not come into play. After all, if the user can break our
    # passive introspection by overriding `type.mro()` in the metaclass, how is
    # that fundamentally different from simply overriding magic methods, which
    # such introspection is designed to bypass in the first place? And as you
    # can see, some functions in this module essentially just replicate the
    # behavior of the interpreter's own C-level functions, which are immune to
    # the edge cases, and are thus the ideal of truly passive introspection
    # (which is what we are aiming for).

    try:
        mro = _pytype_getmro_static(owner)
    except TypeError:
        msg = "the first argument must be a class"
        raise TypeError(msg) from None

    try:
        name = ensurestr_static(name)
    except TypeError:
        msg = "the second argument must be a string"
        raise TypeError(msg) from None

    it = iter(mro)
    if after is not _MISSING:
        for base in it:
            if base is after:
                break
        else:
            try:
                after_name = getname_static(after)
            except TypeError:
                msg = "the `after` must be a class"
                raise TypeError(msg) from None
            else:
                owner_name = getname_static(owner)

            msg = f"type object {after_name!r} is not in MRO of {owner_name!r}"
            raise ValueError(msg)

    for base in it:
        try:
            base_vars = _pytype_getvars_static(base)
        except TypeError:
            owner_name = getname_static(owner)

            msg = (
                f"MRO of {owner_name!r} has a non-class object at"
                f" {id(base):#x}"
            )
            raise ValueError(msg) from None

        if name in base_vars:
            try:
                member = base_vars[name]
            except KeyError:  # a race condition
                continue
        else:
            continue

        if type(member) is nonmember:
            try:
                member_name = member.__name__
            except AttributeError:  # not assigned (invalid)
                return member

            if member_name != name:  # foreign (invalid)
                return member

            break

        if type(member) is classonly:
            try:
                member_name = member.__name__
            except AttributeError:  # not assigned (invalid)
                return member

            if member_name != name:  # foreign (invalid)
                return member

            if instance is not None:
                break

            if member:  # holds a constant member
                return member.__wrapped__

            member_owner = member.__objclass__
            if member_owner is not base:
                for base in it:  # ruff: ignore[redefined-for-or-with-target]
                    if base is member_owner:
                        break
                else:  # precedes `base` (recursion) or is foreign (invalid)
                    return member

            continue

        return member

    return _NOTHING


@overload
def lookup_static(
    owner: type[_T],
    name: str,
    /,
    instance: _T | None = None,
    *,
    after: type,
    default: _D,
) -> Any | _D: ...
@overload
def lookup_static(
    owner: type[_T],
    name: str,
    /,
    instance: _T | None = None,
    *,
    after: type,
) -> Any: ...
@overload
def lookup_static(
    owner: type[_T],
    name: str,
    /,
    instance: _T | None = None,
    *,
    default: _D,
) -> Any | _D: ...
@overload
def lookup_static(
    owner: type[_T],
    name: str,
    /,
    instance: _T | None = None,
) -> Any: ...
def lookup_static(
    owner,
    name,
    /,
    instance=None,
    *,
    after=_MISSING,
    default=_MISSING,
):
    member = _lookup_static_noerror(owner, name, instance, after=after)
    if member is _NOTHING:
        if default is _MISSING:
            owner_name = getname_static(owner)
            name = ensurestr_static(name)

            msg = f"type object {owner_name!r} has no member {name!r}"
            raise LookupError(msg)

        return default

    return member


@overload
def resolve_special(
    owner: type[_T],
    name: str,
    /,
    instance: _T | None = None,
    *,
    after: type,
    default: _D,
) -> Any | _D: ...
@overload
def resolve_special(
    owner: type[_T],
    name: str,
    /,
    instance: _T | None = None,
    *,
    after: type,
) -> Any: ...
@overload
def resolve_special(
    owner: type[_T],
    name: str,
    /,
    instance: _T | None = None,
    *,
    default: _D,
) -> Any | _D: ...
@overload
def resolve_special(
    owner: type[_T],
    name: str,
    /,
    instance: _T | None = None,
) -> Any: ...
def resolve_special(
    owner,
    name,
    /,
    instance=None,
    *,
    after=_MISSING,
    default=_MISSING,
):
    member = _lookup_static_noerror(owner, name, instance, after=after)
    if member is _NOTHING:
        if default is _MISSING:
            owner_name = getname_static(owner)
            name = ensurestr_static(name)

            msg = f"type object {owner_name!r} has no member {name!r}"
            raise LookupError(msg)

        return default

    try:
        # The interpreter calls the `__get__()` method as-is, without any
        # recursive resolution (that is, if you define the `__get__()` method
        # via a non-callable descriptor, such as `property`, it will not work
        # as you might expect), and we replicate this behavior. It is the only
        # one of its kind; the `__set__()`, `__delete__()`, and
        # `__set_name__()` methods are resolved as regular special methods.
        descr_get = _lookup_static_noerror(type(member), "__get__")
    except TypeError:
        owner_name = getname_static(owner)
        name = ensurestr_static(name)

        msg = (
            f"type object {owner_name!r} has member {name!r} at"
            f" {id(member):#x}, but its type is not a class"
        )
        raise TypeError(msg) from None
    if descr_get is _NOTHING:
        return member

    return descr_get(member, instance, owner)


# ruff: ignore[module-import-not-at-top-of-file]
from ._static_descr import classonly, nonmember  # a circular import
