"""Motors: a joint that runs at a speed or follows a function of time.

A function is read as arithmetic in `t`, the seconds since the motors were
started, with angles in degrees: "30*sin(360*t)" swings 30 degrees either
way once a second. Nothing but numbers, `t` and the functions below is
taken, so a file cannot run code.
"""

from __future__ import annotations

import ast
import math
import operator

_DEG = math.pi / 180.0
_FUNCTIONS = {
    "sin": lambda a: math.sin(a * _DEG), "cos": lambda a: math.cos(a * _DEG),
    "tan": lambda a: math.tan(a * _DEG),
    "asin": lambda x: math.asin(x) / _DEG,
    "acos": lambda x: math.acos(x) / _DEG,
    "atan": lambda x: math.atan(x) / _DEG,
    "sqrt": math.sqrt, "abs": abs, "exp": math.exp, "log": math.log,
    "floor": math.floor, "ceil": math.ceil, "round": round,
    "min": min, "max": max, "sign": lambda x: math.copysign(1.0, x) if x
    else 0.0,
}
_NAMES = {"pi": math.pi, "e": math.e}
_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub,
           ast.Mult: operator.mul, ast.Div: operator.truediv,
           ast.Pow: operator.pow, ast.Mod: operator.mod}
_UNARY = {ast.USub: operator.neg, ast.UAdd: operator.pos}


def formula(text: str):
    """A function of `t` from its text; ValueError says what is wrong."""
    text = text.strip().replace("^", "**")
    try:
        tree = ast.parse(text, mode="eval").body
    except SyntaxError:
        raise ValueError(f"{text} is not a formula.") from None

    def check(node):
        if isinstance(node, ast.Constant) and isinstance(
                node.value, (int, float)):
            return
        if isinstance(node, ast.Name) and (node.id == "t"
                                           or node.id in _NAMES):
            return
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            check(node.left)
            check(node.right)
            return
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            check(node.operand)
            return
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in _FUNCTIONS and not node.keywords):
            for arg in node.args:
                check(arg)
            return
        raise ValueError(f"{text} may hold only numbers, t, + - * / ^ and "
                         "functions such as sin.")

    check(tree)

    def run(node, t):
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            return t if node.id == "t" else _NAMES[node.id]
        if isinstance(node, ast.BinOp):
            return _BINARY[type(node.op)](run(node.left, t),
                                          run(node.right, t))
        if isinstance(node, ast.UnaryOp):
            return _UNARY[type(node.op)](run(node.operand, t))
        return _FUNCTIONS[node.func.id](*(run(a, t) for a in node.args))

    def at(t: float) -> float:
        try:
            value = float(run(tree, float(t)))
        except (ArithmeticError, ValueError, TypeError):
            return math.nan
        return value if math.isfinite(value) else math.nan

    return at


def value_at(joint, start: float, t: float) -> float | None:
    """Where a joint's motor has it `t` seconds after it started at
    `start`, None where its function has no value then. At a constant
    speed it swings back and forth between both limits, and stops at only
    one."""
    speed, text = joint.motor
    if text:
        try:
            value = formula(text)(t)
        except ValueError:
            return None
        return None if math.isnan(value) else joint.clamped(value)
    value = start + speed * t
    low, high = joint.low, joint.high
    if low is None or high is None or high <= low:
        return joint.clamped(value)
    span = high - low
    gone = (value - low) % (2 * span)
    return low + (gone if gone <= span else 2 * span - gone)
