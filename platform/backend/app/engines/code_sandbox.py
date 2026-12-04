"""A small JSON-state language. Only direct calls and three container methods exist."""

import ast
import builtins
import json
import math
import operator
import os
import subprocess
from threading import Timer
import sys
from pathlib import Path

PURE = (
    "dict",
    "list",
    "set",
    "len",
    "sum",
    "min",
    "max",
    "all",
    "any",
    "abs",
    "round",
    "range",
    "sorted",
    "enumerate",
    "zip",
)
METHODS = {"values", "append", "remove"}
ALLOWED = (
    ast.Module,
    ast.FunctionDef,
    ast.arguments,
    ast.arg,
    ast.Return,
    ast.Assign,
    ast.Subscript,
    ast.Name,
    ast.Load,
    ast.Store,
    ast.Constant,
    ast.If,
    ast.Expr,
    ast.Call,
    ast.Compare,
    ast.BoolOp,
    ast.UnaryOp,
    ast.And,
    ast.Or,
    ast.Not,
    ast.USub,
    ast.UAdd,
    ast.Eq,
    ast.NotEq,
    ast.GtE,
    ast.Gt,
    ast.Lt,
    ast.LtE,
    ast.In,
    ast.NotIn,
    ast.Dict,
    ast.List,
    ast.Tuple,
    ast.BinOp,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Expression,
    ast.GeneratorExp,
    ast.comprehension,
)


class Invalid(ValueError):
    pass


class IsolationUnavailable(RuntimeError):
    pass


class Allowlist(ast.NodeVisitor):
    def generic_visit(self, node):
        if type(node) not in ALLOWED:
            raise Invalid(f"Unsupported syntax: {type(node).__name__}")
        super().generic_visit(node)

    def visit_Name(self, node):
        if node.id.startswith("_") or node.id in {
            "step",
            "open",
            "eval",
            "exec",
            "compile",
            "subprocess",
            "globals",
            "locals",
        }:
            raise Invalid("Reserved name")
        if isinstance(node.ctx, ast.Store) and node.id in PURE:
            raise Invalid("Reserved primitive")

    def visit_FunctionDef(self, node):
        if (
            node.name != "step"
            or [a.arg for a in node.args.args] != ["state", "action"]
            or node.decorator_list
            or node.returns
            or node.args.defaults
            or node.args.kw_defaults
            or node.args.vararg
            or node.args.kwarg
            or node.args.kwonlyargs
            or node.args.posonlyargs
            or any(a.annotation for a in node.args.args)
        ):
            raise Invalid("Expected def step(state, action)")
        self.generic_visit(node)

    def visit_Call(self, node):
        if node.keywords:
            raise Invalid("Only positional calls are supported")
        fn = node.func
        if isinstance(fn, ast.Attribute) and fn.attr in METHODS:
            self.visit(fn.value)
        elif not isinstance(fn, ast.Name) or fn.id not in PURE:
            raise Invalid("Unsupported call")
        for arg in node.args:
            self.visit(arg)

    def visit_GeneratorExp(self, node):
        if len(node.generators) != 1 or node.generators[0].is_async:
            raise Invalid("Expected one finite generator")
        self.generic_visit(node)


def parse(model):
    tree = ast.parse(model["code"])
    if (
        len(tree.body) != 1
        or not isinstance(tree.body[0], ast.FunctionDef)
        or sum(isinstance(n, ast.FunctionDef) for n in ast.walk(tree)) != 1
    ):
        raise Invalid("Submit a single transition function")
    trees = [tree] + [ast.parse(expr, mode="eval") for expr in model["invariants"]]
    for item in trees:
        if sum(1 for _ in ast.walk(item)) > 500:
            raise Invalid("Program exceeds node budget")
        if isinstance(item, ast.Expression) and any(
            isinstance(n, ast.Attribute) and n.attr in {"append", "remove"}
            for n in ast.walk(item)
        ):
            raise Invalid("Invariant predicates must be read-only")
        Allowlist().visit(item)
    return trees


def bounded(value, budget=None, depth=0):
    if budget is None:
        budget = [8192]
    budget[0] -= 1
    if budget[0] < 0 or depth > 24:
        raise Invalid("State exceeds structural budget")
    if isinstance(value, (dict, list, tuple, set)):
        for item in value.values() if isinstance(value, dict) else value:
            bounded(item, budget, depth + 1)
    elif isinstance(value, str):
        budget[0] -= len(value) // 8
        if len(value) > 8192 or budget[0] < 0:
            raise Invalid("Text exceeds state budget")
    elif (
        type(value) is int
        and value.bit_length() > 256
        or type(value) is float
        and not math.isfinite(value)
    ):
        raise Invalid("Number outside model limits")
    return value


OPS = {
    "Add": operator.add,
    "Sub": operator.sub,
    "Mult": operator.mul,
    "Div": operator.truediv,
}


def arithmetic(op, left, right):
    if type(left) not in (int, float) or type(right) not in (int, float):
        raise Invalid("Arithmetic requires numbers")
    return bounded(OPS[op](bounded(left), bounded(right)))


def small_range(*args):
    result = range(*args)
    if len(result) > 256:
        raise Invalid("Range exceeds step budget")
    return result


class Meter(ast.NodeTransformer):
    def visit_BinOp(self, node):
        return ast.copy_location(
            ast.Call(
                ast.Name("_arithmetic", ast.Load()),
                [
                    ast.Constant(type(node.op).__name__),
                    self.visit(node.left),
                    self.visit(node.right),
                ],
                [],
            ),
            node,
        )

    def visit_Assign(self, node):
        self.generic_visit(node)
        node.value = ast.Call(ast.Name("_bounded", ast.Load()), [node.value], [])
        return node


def evaluate(data):
    model, plan = data["model"], data["plan"]
    tree, *rules = [ast.fix_missing_locations(Meter().visit(t)) for t in parse(model)]
    scope = {k: getattr(builtins, k) for k in PURE}
    scope.update(
        __builtins__={}, range=small_range, _arithmetic=arithmetic, _bounded=bounded
    )
    exec(compile(tree, "<transition>", "exec"), scope)
    checks = [compile(t, "<invariant>", "eval") for t in rules]
    state = bounded(data["initial_state"])
    trace, violations = [], []
    for index, action in enumerate(plan, 1):
        before = json.loads(json.dumps(state, allow_nan=False))
        state = bounded(scope["step"](state, bounded(action)))
        if type(state) is not dict:
            raise Invalid("Transition must return a JSON object")
        state = json.loads(json.dumps(state, allow_nan=False))
        broken = [
            expr
            for expr, code in zip(model["invariants"], checks)
            if not eval(code, {**scope, "state": state})
        ]
        violations.extend(v for v in broken if v not in violations)
        trace.append(
            {
                "step": index,
                "state": state,
                "action": action,
                "ok": not broken,
                "violations": broken,
                "diff": diff(before, state),
            }
        )
        if sum(len(json.dumps(t)) for t in trace) > 200000:
            raise Invalid("Trace exceeds output budget")
    return {
        "trace": trace,
        "violated_invariants": violations,
        "safe_to_execute": not violations,
        "first_violation_step": next((t["step"] for t in trace if not t["ok"]), None),
    }


def diff(expected, observed, path=""):
    if type(expected) is dict and type(observed) is dict:
        changes = []
        for key in sorted(expected.keys() | observed.keys()):
            child = path + "/" + key.replace("~", "~0").replace("/", "~1")
            if key in expected and key in observed:
                changes.extend(diff(expected[key], observed[key], child))
            else:
                changes.append(
                    {
                        "path": child,
                        "operation": "remove" if key in expected else "add",
                        "predicted": expected.get(key),
                        "observed": observed.get(key),
                    }
                )
        return changes
    return (
        []
        if type(expected) is type(observed) and expected == observed
        else [
            {
                "path": path,
                "operation": "replace",
                "predicted": expected,
                "observed": observed,
            }
        ]
    )


def execute(model, plan, initial):
    environment = os.getenv("WORLDOS_ENVIRONMENT", "development").strip().lower()
    if environment not in {"development", "test"}:
        raise IsolationUnavailable(
            "Sandbox execution is disabled outside development/test until an isolated runner is configured."
        )
    data = json.dumps(
        {"model": model, "plan": plan, "initial_state": initial}, allow_nan=False
    )
    if len(data) > 100000:
        raise Invalid("Input exceeds sandbox budget")
    command = [
        getattr(sys, "_base_executable", sys.executable),
        "-I",
        "-S",
        str(Path(__file__).resolve()),
    ]
    reply = invoke_worker(command, data)
    if "error" in reply:
        raise Invalid(reply["error"])
    return reply


def invoke_worker(command, data):
    # No model input is available during interpreter startup. The hard execution
    # deadline begins before the parent sends the plan to the ready worker.
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        env={k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ},
    ) as child:
        startup = Timer(15, child.kill)
        startup.start()
        try:
            if child.stdout.readline().strip() != "READY":
                raise Invalid("Sandbox initialization failed")
        finally:
            startup.cancel()
        deadline = Timer(0.5, child.kill)
        deadline.start()
        try:
            child.stdin.write(data + "\n")
            child.stdin.flush()
            reply = child.stdout.readline()
            if not reply:
                raise Invalid("Sandbox deadline or resource budget exceeded")
            return json.loads(reply)
        except (BrokenPipeError, OSError) as exc:
            raise Invalid("Sandbox deadline or resource budget exceeded") from exc
        finally:
            deadline.cancel()
            if child.poll() is None:
                child.kill()


if __name__ == "__main__":
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from worker_limits import limit_memory

        limit_memory(128 * 1024**2)
        print("READY", flush=True)
        print(
            json.dumps(evaluate(json.loads(sys.stdin.readline())), allow_nan=False),
            flush=True,
        )
    except Exception as err:
        print(
            json.dumps({"error": f"{type(err).__name__}: {str(err)[:180]}"}), flush=True
        )
