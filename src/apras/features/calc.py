"""Exact arithmetic. Language models guess at long sums, so Apras works them out itself."""

from __future__ import annotations

import ast
import operator
import re
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal, DivisionByZero, InvalidOperation, localcontext

MAX_LENGTH, MAX_POWER, DIGITS = 2000, 200, 40

_BINARY: dict[type[ast.operator], Callable[[Decimal, Decimal], Decimal]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}


def _average(*values: Decimal) -> Decimal:
    return sum(values, Decimal(0)) / len(values)


def _median(*values: Decimal) -> Decimal:
    ordered, middle = sorted(values), len(values) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _round(value: Decimal, places: Decimal = Decimal(0)) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-int(places)))


_FUNCTIONS: dict[str, Callable[..., Decimal]] = {
    "sum": lambda *values: sum(values, Decimal(0)),
    "avg": _average,
    "average": _average,
    "mean": _average,
    "median": _median,
    "min": min,
    "max": max,
    "abs": abs,
    "round": _round,
    "sqrt": lambda value: value.sqrt(),
    "count": lambda *values: Decimal(len(values)),
}


class CalcError(ValueError):
    """A problem with a sum, in words that can be shown."""


def calculate(expression: str) -> str:
    """Work out an expression such as "(1,240.50 + 99) * 8%" and return plain digits."""
    text = expression.strip().rstrip("=").strip()
    if not text or len(text) > MAX_LENGTH:
        raise CalcError("There is nothing to work out." if not text else "That sum is too long.")
    text = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", text)  # 1,240 is a number, not two
    text = re.sub(r"[$€£₹¥]", "", text).replace("×", "*").replace("÷", "/").replace("−", "-")
    text = re.sub(r"%\s*of\b", "% *", text).replace("^", "**")
    text = re.sub(r"(\d+(?:\.\d+)?)\s*%(?!\s*[\d(])", r"(\1/100)", text)
    try:
        tree = ast.parse(text, mode="eval")
        with localcontext() as context:
            context.prec, context.rounding = DIGITS, ROUND_HALF_UP
            return _plain(_value(tree.body, text))
    except CalcError:
        raise
    except (DivisionByZero, ZeroDivisionError) as exc:
        raise CalcError("That divides by zero.") from exc
    except (SyntaxError, InvalidOperation, ArithmeticError, TypeError, ValueError) as exc:
        raise CalcError("That is not a sum I can work out.") from exc


def _value(node: ast.expr, source: str) -> Decimal:
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return Decimal(ast.get_source_segment(source, node) or "")  # the digits as written
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = _value(node.operand, source)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp):
        left, right = _value(node.left, source), _value(node.right, source)
        if isinstance(node.op, ast.Pow):
            if abs(right) > MAX_POWER:
                raise CalcError("That power is too large.")
            return left**right
        action = _BINARY.get(type(node.op))
        if action is not None:
            return action(left, right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        function = _FUNCTIONS.get(node.func.id.lower())
        values: list[Decimal] = []
        for argument in node.args:
            if isinstance(argument, (ast.List, ast.Tuple)):
                values += [_value(item, source) for item in argument.elts]
            else:
                values.append(_value(argument, source))
        if function is not None and values:
            return function(*values)
    raise CalcError("That is not a sum I can work out.")


def _plain(value: Decimal) -> str:
    """No exponent, no trailing zeros, and never more digits than are useful."""
    if value == value.to_integral_value():
        return f"{value.quantize(Decimal(1)):f}" if abs(value) < Decimal(10) ** 30 else f"{value:E}"
    return f"{value:.12f}".rstrip("0").rstrip(".")
