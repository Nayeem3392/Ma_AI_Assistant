"""Safe calculator (AST whitelist — never eval) and unit conversion."""
from __future__ import annotations

import ast
import math
import operator
import re

_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod, ast.Pow: operator.pow,
    ast.USub: operator.neg, ast.UAdd: operator.pos,
}
_FUNCS = {"sqrt": math.sqrt, "abs": abs, "round": round, "log": math.log10,
          "ln": math.log, "sin": math.sin, "cos": math.cos, "tan": math.tan}
_CONSTS = {"pi": math.pi, "e": math.e}
_WORDS = [(r"\bplus\b", "+"), (r"\bminus\b", "-"), (r"\btimes\b", "*"),
          (r"\bmultiplied by\b", "*"), (r"\bdivided by\b", "/"),
          (r"\bover\b", "/"), (r"\binto\b", "*"), (r"\^", "**"),
          (r"×", "*"), (r"÷", "/"), (r"\bpercent of\b", "/100*")]


class CalcError(ValueError):
    pass


def _eval(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise CalcError("Exponent too large.")
        return _OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
            and node.func.id in _FUNCS and len(node.args) == 1 and not node.keywords:
        return float(_FUNCS[node.func.id](_eval(node.args[0])))
    raise CalcError("That expression is not allowed.")


def calculate(expression: str) -> float:
    expr = expression.strip().lower().rstrip("?.")
    for pattern, repl in _WORDS:
        expr = re.sub(pattern, repl, expr)
    expr = expr.replace(",", "")
    if not re.fullmatch(r"[0-9a-z\s\.\+\-\*/%\(\)]+", expr) or not any(c.isdigit() for c in expr):
        raise CalcError("I could not read that as a calculation.")
    try:
        result = _eval(ast.parse(expr, mode="eval"))
    except (SyntaxError, ZeroDivisionError, OverflowError, ValueError) as exc:
        raise CalcError(f"Calculation failed: {exc}") from exc
    if not math.isfinite(result):
        raise CalcError("Result is not a finite number.")
    return result


def format_number(value: float) -> str:
    if value == int(value) and abs(value) < 1e15:
        return f"{int(value):,}"
    return f"{value:,.6f}".rstrip("0").rstrip(".")


# -- units ---------------------------------------------------------------
_LENGTH = {"mm": 0.001, "cm": 0.01, "m": 1.0, "meter": 1.0, "meters": 1.0,
           "metre": 1.0, "metres": 1.0, "km": 1000.0, "kilometer": 1000.0,
           "kilometers": 1000.0, "inch": 0.0254, "inches": 0.0254,
           "ft": 0.3048, "foot": 0.3048, "feet": 0.3048,
           "mile": 1609.344, "miles": 1609.344, "yard": 0.9144, "yards": 0.9144}
_MASS = {"g": 0.001, "gram": 0.001, "grams": 0.001, "kg": 1.0, "kilo": 1.0,
         "kilos": 1.0, "kilogram": 1.0, "kilograms": 1.0,
         "lb": 0.45359237, "lbs": 0.45359237, "pound": 0.45359237,
         "pounds": 0.45359237, "oz": 0.0283495, "tonne": 1000.0, "ton": 1000.0}
_VOLUME = {"ml": 0.001, "l": 1.0, "liter": 1.0, "liters": 1.0, "litre": 1.0,
           "litres": 1.0, "gallon": 3.78541, "gallons": 3.78541, "cup": 0.236588,
           "cups": 0.236588}
_TIME = {"second": 1.0, "seconds": 1.0, "sec": 1.0, "minute": 60.0,
         "minutes": 60.0, "min": 60.0, "hour": 3600.0, "hours": 3600.0,
         "day": 86400.0, "days": 86400.0}
_GROUPS = [_LENGTH, _MASS, _VOLUME, _TIME]
_TEMP = {"c", "celsius", "centigrade", "f", "fahrenheit", "k", "kelvin"}


def convert(value: float, src: str, dst: str) -> float:
    src, dst = src.lower(), dst.lower()
    if src in _TEMP and dst in _TEMP:
        celsius = {"c": value, "celsius": value, "centigrade": value,
                   "f": (value - 32) * 5 / 9, "fahrenheit": (value - 32) * 5 / 9,
                   "k": value - 273.15, "kelvin": value - 273.15}[src]
        return {"c": celsius, "celsius": celsius, "centigrade": celsius,
                "f": celsius * 9 / 5 + 32, "fahrenheit": celsius * 9 / 5 + 32,
                "k": celsius + 273.15, "kelvin": celsius + 273.15}[dst]
    for group in _GROUPS:
        if src in group and dst in group:
            return value * group[src] / group[dst]
    raise CalcError(f"I cannot convert {src} to {dst} yet.")
