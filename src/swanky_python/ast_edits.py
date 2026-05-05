# mostly from https://geometricagi.github.io/2026/04/02/ast-edits.html

import ast
import io
import re
import textwrap
import tokenize
from pathlib import Path


class TargetNotFound(ValueError):
    pass


_LEADING_WS_RE = re.compile(r"^[ \t]*")
_CODING_RE = re.compile(r"coding[:=]\s*([-\w.]+)")


def replace_function_body(file, target, new_string):
    """
    target: "function" or "Class.method"

    Replaces only the executable body while preserving decorators, signature,
    and the existing docstring if present.
    """
    path, source, encoding = _read_source(file)
    module = _parse(source, path)
    lines, newline = _lines(source)

    func = _find_function_target(module, target)
    colon_line, colon_col = _header_colon_position(lines, func)
    body_indent = _function_body_indent(lines, func, colon_line)

    header = _header_lines_through_colon(
        lines,
        _node_start_lineno(func),
        colon_line,
        colon_col,
        body_starts_on_colon_line=bool(func.body and func.body[0].lineno == colon_line),
        newline=newline,
    )

    replacement = list(header)

    doc = _docstring_node(func)
    if doc is not None:
        replacement.extend(
            _preserved_docstring_lines(source, lines, doc, body_indent, newline, colon_line)
        )

    replacement.extend(_snippet_lines(new_string, body_indent, newline, default="pass"))

    updated = _replace_line_range(
        lines,
        _node_start_lineno(func),
        func.end_lineno,
        replacement,
    )

    _write_valid_python(path, "".join(updated), encoding)


def replace(file, target, new_string):
    """
    target: "function", "Class.method", "Class", or module-level assignment name.

    Replaces the whole target node.
    """
    path, source, encoding = _read_source(file)
    module = _parse(source, path)
    lines, newline = _lines(source)

    node = _find_replace_target(module, target)
    indent = _line_indent(lines, _node_start_lineno(node))

    replacement = _snippet_lines(new_string, indent, newline, default="pass")

    updated = _replace_line_range(
        lines,
        _node_start_lineno(node),
        node.end_lineno,
        replacement,
    )

    _write_valid_python(path, "".join(updated), encoding)


def add_method(file, target, new_string):
    """
    target: class name

    Appends a new method to the end of the class.
    """
    path, source, encoding = _read_source(file)
    module = _parse(source, path)
    lines, newline = _lines(source)

    cls = _find_class(module, target)
    colon_line, colon_col = _header_colon_position(lines, cls)
    body_indent = _class_body_indent(lines, cls, colon_line)

    method_lines = [newline]
    method_lines.extend(_snippet_lines(new_string, body_indent, newline, default="pass"))

    # One-line class, e.g. `class A: pass`.
    # Convert to a block class before adding the method.
    if cls.body and cls.body[0].lineno == colon_line:
        header = _header_lines_through_colon(
            lines,
            _node_start_lineno(cls),
            colon_line,
            colon_col,
            body_starts_on_colon_line=True,
            newline=newline,
        )

        existing_body = []
        for stmt in cls.body:
            segment = ast.get_source_segment(source, stmt)
            if segment:
                existing_body.extend(_snippet_lines(segment, body_indent, newline, default=None))

        replacement = header + existing_body + method_lines

        updated = _replace_line_range(
            lines,
            _node_start_lineno(cls),
            cls.end_lineno,
            replacement,
        )
    else:
        updated = _insert_after_line(lines, cls.end_lineno, method_lines)

    _write_valid_python(path, "".join(updated), encoding)


def add_before(file, target, new_string):
    """
    target: module-level function, class, assignment name, or "Class.method".
    """
    path, source, encoding = _read_source(file)
    module = _parse(source, path)
    lines, newline = _lines(source)

    node = _find_replace_target(module, target)
    indent = _line_indent(lines, _node_start_lineno(node))
    insertion = _snippet_lines(new_string, indent, newline, default="pass")

    updated = _insert_before_line(lines, _node_start_lineno(node), insertion)
    _write_valid_python(path, "".join(updated), encoding)


def add_after(file, target, new_string):
    """
    target: module-level function, class, assignment name, or "Class.method".
    """
    path, source, encoding = _read_source(file)
    module = _parse(source, path)
    lines, newline = _lines(source)

    node = _find_replace_target(module, target)
    indent = _line_indent(lines, _node_start_lineno(node))
    insertion = _snippet_lines(new_string, indent, newline, default="pass")

    updated = _insert_after_line(lines, node.end_lineno, insertion)
    _write_valid_python(path, "".join(updated), encoding)


def delete(file, target):
    """
    target: module-level function, class, assignment name, or "Class.method".

    If deleting the only real statement inside a class, leaves a `pass` behind
    so the class remains syntactically valid.
    """
    path, source, encoding = _read_source(file)
    module = _parse(source, path)
    lines, newline = _lines(source)

    node = _find_replace_target(module, target)
    replacement = []

    if "." in target and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        class_name, _method_name = _split_class_target(target)
        cls = _find_class(module, class_name)

        remaining_body = [stmt for stmt in cls.body if stmt is not node]

        if not remaining_body:
            indent = _line_indent(lines, _node_start_lineno(node))
            replacement = [indent + "pass" + newline]

    updated = _replace_line_range(
        lines,
        _node_start_lineno(node),
        node.end_lineno,
        replacement,
    )

    _write_valid_python(path, "".join(updated), encoding)


def add_imports(file, new_string):
    """
    Adds one or more import statements after the existing leading imports.

    Example:
        add_imports("app.py", '''
        import os
        from pathlib import Path
        ''')
    """
    path, source, encoding = _read_source(file)
    module = _parse(source, path)
    lines, newline = _lines(source)

    import_lines = _snippet_lines(new_string, "", newline, default=None)
    if not import_lines:
        return

    # Validate that new_string contains only import statements.
    parsed_imports = _parse("".join(import_lines), path)
    if not parsed_imports.body or not all(
        isinstance(node, (ast.Import, ast.ImportFrom))
        for node in parsed_imports.body
    ):
        raise ValueError("add_imports only accepts import statements")

    insert_after = _import_insert_after_lineno(module, lines)

    updated = _insert_after_line(lines, insert_after, import_lines)
    _write_valid_python(path, "".join(updated), encoding)


# ----------------------------
# Finding targets
# ----------------------------

def _normalize_target(target: str) -> str:
    target = target.strip()

    assignment_match = re.match(r"^([A-Za-z_]\w*)\s*=(?!=).*$", target)
    if assignment_match:
        return assignment_match.group(1)

    class_match = re.match(r"^(?:class\s+)?([A-Za-z_]\w*)\s*:?\s*$", target)
    if class_match:
        return class_match.group(1)

    return target


def _find_function_target(module: ast.Module, target: str):
    target = target.strip()

    if "." in target:
        class_name, method_name = _split_class_target(target)
        cls = _find_class(module, class_name)

        for node in cls.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == method_name:
                return node

        raise TargetNotFound(f"Method not found: {target}")

    for node in module.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == target:
            return node

    raise TargetNotFound(f"Function not found: {target}")


def _find_replace_target(module: ast.Module, target: str):
    target = _normalize_target(target)

    if "." in target:
        return _find_function_target(module, target)

    return _find_module_target(module, target)


def _find_module_target(module: ast.Module, target: str):
    target = _normalize_target(target)

    if "." in target:
        raise TargetNotFound(f"Expected a module-level target, got: {target}")

    for node in module.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name == target:
                return node

        if _assignment_has_name(node, target):
            return node

    raise TargetNotFound(f"Module-level target not found: {target}")


def _find_class(module: ast.Module, class_name: str):
    class_name = _normalize_target(class_name)

    for node in module.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return node

    raise TargetNotFound(f"Class not found: {class_name}")


def _split_class_target(target: str):
    parts = target.split(".")
    if len(parts) != 2 or not all(part.strip() for part in parts):
        raise ValueError(f"Expected target like 'Class.method', got: {target!r}")

    return _normalize_target(parts[0]), parts[1].strip()


def _assignment_has_name(node: ast.AST, name: str) -> bool:
    if isinstance(node, ast.Assign):
        return any(name in _target_names(t) for t in node.targets)

    if isinstance(node, ast.AnnAssign):
        return name in _target_names(node.target)

    if isinstance(node, ast.AugAssign):
        return name in _target_names(node.target)

    type_alias = getattr(ast, "TypeAlias", None)
    if type_alias is not None and isinstance(node, type_alias):
        return name in _target_names(node.name)

    return False


def _target_names(node: ast.AST):
    if isinstance(node, ast.Name):
        yield node.id
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts:
            yield from _target_names(elt)


# ----------------------------
# AST/source helpers
# ----------------------------

def _read_source(file):
    path = Path(file)

    with path.open("rb") as f:
        encoding, _ = tokenize.detect_encoding(f.readline)

    return path, path.read_text(encoding=encoding), encoding


def _write_valid_python(path: Path, source: str, encoding: str):
    _parse(source, path)
    path.write_text(source, encoding=encoding)


def _parse(source: str, path: Path):
    try:
        return ast.parse(source, filename=str(path), type_comments=True)
    except SyntaxError as e:
        raise SyntaxError(f"{path}: resulting file is not valid Python: {e}") from e


def _lines(source: str):
    newline = "\r\n" if "\r\n" in source else "\n"
    lines = source.splitlines(keepends=True)

    # Avoid concatenating inserted code onto an unterminated final line.
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += newline

    return lines, newline


def _node_start_lineno(node: ast.AST) -> int:
    starts = [node.lineno]

    for deco in getattr(node, "decorator_list", []):
        starts.append(deco.lineno)

    return min(starts)


def _line_indent(lines, lineno: int) -> str:
    if lineno < 1 or lineno > len(lines):
        return ""

    return _LEADING_WS_RE.match(lines[lineno - 1]).group(0)


def _child_indent(lines, parent_indent: str) -> str:
    candidates = []

    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue

        indent = _LEADING_WS_RE.match(line).group(0)
        if indent.startswith(parent_indent) and len(indent) > len(parent_indent):
            candidates.append(indent)

    if candidates:
        return min(candidates, key=len)

    return parent_indent + ("\t" if parent_indent.endswith("\t") else "    ")


def _snippet_lines(snippet, indent: str, newline: str, *, default: str | None):
    snippet = "" if snippet is None else str(snippet)
    snippet = snippet.replace("\r\n", "\n").replace("\r", "\n")
    snippet = textwrap.dedent(snippet).strip("\n")

    if not snippet.strip():
        if default is None:
            return []
        snippet = default

    result = []
    for line in snippet.split("\n"):
        if line:
            result.append(indent + line + newline)
        else:
            result.append(newline)

    return result


def _replace_line_range(lines, start_lineno: int, end_lineno: int, replacement_lines):
    """
    1-indexed, inclusive line range.
    """
    start_index = max(start_lineno - 1, 0)
    end_index = max(end_lineno, start_index)

    return lines[:start_index] + list(replacement_lines) + lines[end_index:]


def _insert_before_line(lines, lineno: int, insertion_lines):
    index = max(lineno - 1, 0)
    return lines[:index] + list(insertion_lines) + lines[index:]


def _insert_after_line(lines, lineno: int, insertion_lines):
    index = max(lineno, 0)
    return lines[:index] + list(insertion_lines) + lines[index:]


# ----------------------------
# Function/class body helpers
# ----------------------------

def _docstring_node(node):
    if not getattr(node, "body", None):
        return None

    first = node.body[0]
    if not isinstance(first, ast.Expr):
        return None

    value = first.value

    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return first

    if isinstance(value, ast.Str):
        return first

    return None


def _header_colon_position(lines, node: ast.AST):
    """
    Returns (lineno, col_offset) for the colon ending a class/function header.
    """
    if not getattr(node, "body", None):
        raise ValueError(f"Node has no body: {node!r}")

    # Include through the first body statement line so one-line suites work.
    start_line = node.lineno
    end_line = max(start_line, node.body[0].lineno)
    snippet = "".join(lines[start_line - 1:end_line])

    nesting = 0
    reader = io.StringIO(snippet).readline

    for tok in tokenize.generate_tokens(reader):
        tok_type, tok_text, tok_start, _tok_end, _line_text = tok

        if tok_type != tokenize.OP:
            continue

        if tok_text in "([{":
            nesting += 1
        elif tok_text in ")]}":
            nesting -= 1
        elif tok_text == ":" and nesting == 0:
            return start_line + tok_start[0] - 1, tok_start[1]

    raise ValueError(f"Could not find header colon for {getattr(node, 'name', node)!r}")


def _header_lines_through_colon(
    lines,
    start_lineno: int,
    colon_lineno: int,
    colon_col: int,
    *,
    body_starts_on_colon_line: bool,
    newline: str,
):
    result = list(lines[start_lineno - 1:colon_lineno - 1])

    colon_line = lines[colon_lineno - 1]

    if body_starts_on_colon_line:
        result.append(colon_line[: colon_col + 1] + newline)
    else:
        if not colon_line.endswith(("\n", "\r")):
            colon_line += newline
        result.append(colon_line)

    return result


def _function_body_indent(lines, func, colon_line: int) -> str:
    if func.body and func.body[0].lineno > colon_line:
        return _line_indent(lines, func.body[0].lineno)

    parent_indent = _line_indent(lines, func.lineno)
    return _child_indent(lines, parent_indent)


def _class_body_indent(lines, cls, colon_line: int) -> str:
    if cls.body and cls.body[0].lineno > colon_line:
        return _line_indent(lines, cls.body[0].lineno)

    parent_indent = _line_indent(lines, cls.lineno)
    return _child_indent(lines, parent_indent)


def _preserved_docstring_lines(source, lines, doc, body_indent: str, newline: str, colon_line: int):
    """
    Preserve normal full-line docstrings exactly. For one-line suites, convert
    the docstring into an indented block line.
    """
    if doc.lineno > colon_line and _docstring_occupies_full_lines(lines, doc):
        result = list(lines[doc.lineno - 1:doc.end_lineno])

        if result and not result[-1].endswith(("\n", "\r")):
            result[-1] += newline

        return result

    segment = ast.get_source_segment(source, doc)
    if segment is None:
        segment = '"""' + ast.get_docstring(ast.Module(body=[doc], type_ignores=[])) + '"""'

    return _snippet_lines(segment, body_indent, newline, default=None)


def _docstring_occupies_full_lines(lines, doc) -> bool:
    first_line = lines[doc.lineno - 1]
    last_line = lines[doc.end_lineno - 1]

    before = first_line[:doc.col_offset]
    after = last_line[doc.end_col_offset:]

    if before.strip():
        return False

    if after.strip() and not after.lstrip().startswith("#"):
        return False

    return True


# ----------------------------
# Import placement
# ----------------------------

def _import_insert_after_lineno(module: ast.Module, lines) -> int:
    """
    Returns the 1-indexed line number after which to insert imports.
    Returns 0 to insert at the very beginning.
    """
    body = module.body
    index = 0
    doc = None

    if body:
        maybe_doc = _docstring_node(module)
        if maybe_doc is not None:
            doc = maybe_doc
            index = 1

    last_import = None

    while index < len(body) and isinstance(body[index], (ast.Import, ast.ImportFrom)):
        last_import = body[index]
        index += 1

    if last_import is not None:
        return last_import.end_lineno

    if doc is not None:
        return doc.end_lineno

    return _leading_header_end_lineno(lines)


def _leading_header_end_lineno(lines) -> int:
    """
    Skip shebang, encoding cookie, and leading comments/blanks.
    Returns a 1-indexed line number after which imports should be inserted.
    """
    i = 0

    if i < len(lines) and lines[i].startswith("#!"):
        i += 1

    if i < len(lines) and i < 2 and _CODING_RE.search(lines[i]):
        i += 1

    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped or stripped.startswith("#"):
            i += 1
        else:
            break

    return i
