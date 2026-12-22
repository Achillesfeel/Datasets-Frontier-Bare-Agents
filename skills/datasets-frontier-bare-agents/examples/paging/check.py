"""Build both Python modules and test their arithmetic without importing them."""
import ast
import operator
from pathlib import Path


OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}


def expression(filename):
    text = Path(filename).read_text(encoding="utf-8")
    compile(text, filename, "exec")
    tree = ast.parse(text)
    template = Path(__file__).resolve().parent / "src" / filename
    original = ast.parse(template.read_text(encoding="utf-8")).body[0]
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        raise SystemExit(f"{filename} must define exactly one function.")
    fn = tree.body[0]
    if (fn.name != original.name or ast.dump(fn.args) != ast.dump(original.args)
            or fn.decorator_list or fn.returns or getattr(fn, "type_params", [])):
        raise SystemExit(f"Restore the original {original.name} signature.")
    body = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
    if len(body) != 1 or not isinstance(body[0], ast.Return):
        raise SystemExit(f"{filename} needs a single return statement.")
    return body[0].value


def calculate(node, **values):
    if isinstance(node, ast.Name) and node.id in values:
        return values[node.id]
    if isinstance(node, ast.Constant) and type(node.value) is int and node.value <= 1000:
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -calculate(node.operand, **values)
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        return OPS[type(node.op)](calculate(node.left, **values), calculate(node.right, **values))
    raise SystemExit("Use only the arguments, small integers and +, -, *, // or %.")


def check():
    pages, rows = expression("pages.py"), expression("rows.py")
    for size in (1, 2, 7, 10, 25):
        for total in (0, 1, size - 1, size, size + 1, 2 * size, 21, 1027):
            expected = range(0, total, size)
            count = calculate(pages, total=total, size=size)
            if count != len(expected):
                raise SystemExit(f"page_count({total}, {size}) gave {count}, expected {len(expected)}.")
            for page, offset in enumerate(expected, start=1):
                start = calculate(rows, page=page, size=size)
                if start != offset:
                    raise SystemExit(f"first_row({page}, {size}) gave {start}, expected {offset}.")
    print("Both modules compiled. Page counts and row starts passed for five page sizes.")


if __name__ == "__main__":
    check()
