"""Minimal pytest stand-in for offline verification.

The repo's CI runs real pytest; this runner exists so the pure-logic tests can
be exercised on a host that has no pytest (and no Home Assistant) available.

Supports: plain and ``async def`` test functions, ``pytest.mark.parametrize``,
``pytest.raises``, ``pytest.approx``, ``pytest.skip``/``fail``/``importorskip``,
module-level ``pytest.fixture`` functions (resolved by parameter name, including
fixtures that depend on other fixtures) and a ``caplog`` fixture.
"""
from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import logging
import sys
import traceback
import types

FIXTURES: dict[str, object] = {}


class Skipped(Exception):
    """Raised by pytest.skip()/importorskip(); counted as a skip, not a failure."""


def _parametrize(argnames, argvalues):
    names = (
        [n.strip() for n in argnames.split(",")]
        if isinstance(argnames, str)
        else list(argnames)
    )

    def decorator(func):
        func.__dict__.setdefault("_params", []).append((names, argvalues))
        return func

    return decorator


def _fixture(func=None, **_kwargs):
    def register(f):
        FIXTURES[f.__name__] = f
        return f

    return register(func) if func is not None else register


class _Raises:
    def __init__(self, exc):
        self.exc = exc
        self.value = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            raise AssertionError(f"DID NOT RAISE {self.exc}")
        self.value = exc
        return issubclass(exc_type, self.exc)


class _Approx:
    """pytest.approx(): equality within a relative or absolute tolerance."""

    def __init__(self, expected, rel=1e-6, abs=1e-12):
        self.expected = expected
        self.rel = rel
        self.abs = abs

    def _close(self, actual, expected) -> bool:
        return abs(actual - expected) <= max(
            self.abs, self.rel * max(abs(actual), abs(expected))
        )

    def __eq__(self, other) -> bool:
        if isinstance(self.expected, (list, tuple)):
            if not isinstance(other, (list, tuple)) or len(other) != len(self.expected):
                return False
            return all(self._close(a, e) for a, e in zip(other, self.expected))
        if isinstance(other, (list, tuple)):
            return False
        try:
            return self._close(float(other), float(self.expected))
        except (TypeError, ValueError):
            return NotImplemented

    def __repr__(self) -> str:
        return f"approx({self.expected!r})"


def _skip(reason: str = ""):
    raise Skipped(reason)


def _fail(reason: str = ""):
    raise AssertionError(reason)


def _importorskip(name: str, **_kwargs):
    try:
        return importlib.import_module(name)
    except ImportError as err:
        raise Skipped(f"missing optional dependency: {name}") from err


class _LogCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    @property
    def text(self) -> str:
        return "\n".join(r.getMessage() for r in self.records)

    def messages(self) -> list[str]:
        return [r.getMessage() for r in self.records]

    def at_level(self, level, logger=None):
        """Context manager: raise the level for the duration of the block."""
        capture = self
        root = logging.getLogger()

        class _AtLevel:
            def __enter__(self):
                self.previous = root.level
                root.setLevel(level)
                return capture

            def __exit__(self, *exc_info):
                root.setLevel(self.previous)
                return False

        return _AtLevel()


def _caplog_fixture() -> _LogCapture:
    handler = _LogCapture()
    root = logging.getLogger()
    handler._previous_level = root.level  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    return handler


shim = types.ModuleType("pytest")
shim.mark = types.SimpleNamespace(parametrize=_parametrize)
shim.fixture = _fixture
shim.raises = _Raises
shim.approx = _Approx
shim.skip = _skip
shim.fail = _fail
shim.importorskip = _importorskip
sys.modules["pytest"] = shim

FIXTURES["caplog"] = _caplog_fixture


def load(path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _resolve(name: str, seen: tuple[str, ...] = ()):
    if name in seen:
        raise RuntimeError(f"circular fixture: {' -> '.join(seen + (name,))}")
    factory = FIXTURES.get(name)
    if factory is None:
        return inspect.Parameter.empty
    kwargs = {
        p.name: _resolve(p.name, seen + (name,))
        for p in inspect.signature(factory).parameters.values()
        if p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
    }
    return factory(**kwargs)


def _detach_caplog(value) -> None:
    if isinstance(value, _LogCapture):
        root = logging.getLogger()
        root.removeHandler(value)
        level = getattr(value, "_previous_level", None)
        if level is not None:
            root.setLevel(level)


def _call(func, args):
    """Call *func*, filling any remaining parameters from the fixture table."""
    params = [
        p
        for p in inspect.signature(func).parameters.values()
        if p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
    ]
    kwargs = {}
    for index, param in enumerate(params):
        if index < len(args):
            continue
        value = _resolve(param.name)
        if value is inspect.Parameter.empty:
            raise TypeError(f"fixture {param.name!r} is not defined")
        kwargs[param.name] = value
    try:
        result = func(*args, **kwargs)
        if inspect.iscoroutine(result):
            asyncio.run(result)
    finally:
        for value in kwargs.values():
            _detach_caplog(value)


def run(module) -> tuple[int, int, int]:
    passed = failed = skipped = 0
    for attr in dir(module):
        if not attr.startswith("test_"):
            continue
        func = getattr(module, attr)
        if not callable(func):
            continue
        cases = []
        params = getattr(func, "_params", None)
        if params:
            for names, values in params:
                for value in values:
                    args = tuple(value) if len(names) > 1 else (value,)
                    cases.append((f"{attr}{args!r}", args))
        else:
            cases.append((attr, ()))
        for label, args in cases:
            try:
                _call(func, args)
                passed += 1
                print(f"  PASS {label}")
            except Skipped as err:
                skipped += 1
                print(f"  SKIP {label}: {err}")
            except Exception:
                failed += 1
                print(f"  FAIL {label}")
                traceback.print_exc()
    return passed, failed, skipped


if __name__ == "__main__":
    total_p = total_f = total_s = 0
    for path in sys.argv[1:]:
        print(f"== {path}")
        try:
            module = load(path, path.split("/")[-1].replace(".py", ""))
        except Skipped as err:
            total_s += 1
            print(f"  SKIP (module): {err}")
            continue
        p, f, s = run(module)
        total_p += p
        total_f += f
        total_s += s
    print(f"\n{total_p} passed, {total_f} failed, {total_s} skipped")
    raise SystemExit(1 if total_f else 0)
