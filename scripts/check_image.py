"""Check that an assembled backend (upstream + the fork's files and patches) is whole.

    python3 check_image.py [--static] /app/backend/open_webui

The Dockerfile runs this as its last backend step, so a build that would not
start fails as a build instead of as a crash loop in the live container.
scripts/test_image.sh runs it against a finished image, and
scripts/check_assembly.sh runs the static half on the host without Docker.

Static checks (read files only):
  1. every line scripts/patch_upstream.py should have added is present exactly once;
  2. every fork file and every patched file parses;
  3. every `open_webui...` import in a fork file names a module that exists in
     the tree and a name that module defines, and every name upstream code
     imports from a fork file is still there. A fork module that was never
     installed, or an old fork copy of an upstream file that lacks a newer
     name, is caught here by file and line.

Import checks (skipped with --static; these start the app's module graph):
  4. `import open_webui.main` succeeds, and so does every fork module;
  5. each fork router has routes under its prefix, the fork's settings are on
     app.state.config, and the lifespan hook starts the scheduler loop.

Standard library only. Exit status 1 lists every failed check.
"""

import ast
import contextlib
import importlib
import io
import os
import pathlib
import sys
import traceback

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import overlay_backend  # noqa: E402
import patch_upstream  # noqa: E402

PACKAGE = "open_webui"
PATCHED = ["main.py", "config.py"] + [rel for _, rel, _ in patch_upstream.FILE_PATCHES]
ALL_ROUTERS = patch_upstream.ROUTERS + [patch_upstream.SCHEDULED_JOBS]
CONFIG_NAMES = [patch_upstream.PATCHED_MARK] + patch_upstream.VIDEO_CONFIG
SCHEDULER_START = "    asyncio.create_task(scheduler_loop(app))"

failures = []


def fail(message):
    if message not in failures:
        failures.append(message)
        print(f"FAIL  {message}")


def ok(message):
    print(f"ok    {message}")


def read(path):
    return path.read_bytes().decode("utf-8")


# 1. Patched lines -----------------------------------------------------------


def check_patched_lines(root):
    before = len(failures)
    expected = {
        "main.py": [f"    {name}," for name in CONFIG_NAMES]
        + [f"app.state.config.{name} = {name}" for name in CONFIG_NAMES]
        + [f"    {module}," for module, _, _ in ALL_ROUTERS]
        + [patch_upstream.include(*router) for router in ALL_ROUTERS]
        + [
            "    from open_webui.utils.scheduler import scheduler_loop",
            SCHEDULER_START,
            "                    'enable_video_generation': app.state.config.ENABLE_VIDEO_GENERATION,",
        ],
        "config.py": [f"{name} = PersistentConfig(" for name in CONFIG_NAMES],
    }
    for rel, lines in expected.items():
        present = read(root / rel).split("\n")
        for line in lines:
            count = present.count(line)
            if count != 1:
                fail(f"{rel}: expected the line {line!r} exactly once, found {count}")
    for _, rel, text in patch_upstream.FILE_PATCHES:
        if text not in read(root / rel):
            fail(f"{rel}: the fork's patch is missing ({text!r} not found)")
    shim = overlay_backend.TOOLS_SHIM_MARK.decode()
    count = sum(1 for line in read(root / "utils/tools.py").split("\n") if line.startswith(shim + "("))
    if count != 1:
        fail(f"utils/tools.py: expected exactly one `{shim}`, found {count}")
    if len(failures) == before:
        ok(f"patched lines present once each in {', '.join(PATCHED)} and utils/tools.py")


# 2 and 3. Parsing and import resolution --------------------------------------


class Tree:
    """The backend as files, with what each module defines at its top level."""

    def __init__(self, root):
        self.root = root
        self._parsed = {}
        self._names = {}

    def parse(self, path):
        if path not in self._parsed:
            self._parsed[path] = ast.parse(read(path), str(path))
        return self._parsed[path]

    def module_path(self, dotted):
        parts = dotted.split(".")
        if parts[0] != PACKAGE:
            return None
        base = self.root.joinpath(*parts[1:])
        if len(parts) > 1 and base.with_name(base.name + ".py").is_file():
            return base.with_name(base.name + ".py")
        if (base / "__init__.py").is_file():
            return base / "__init__.py"
        return base if base.is_dir() else None

    def names(self, path):
        """Top-level names of a module, or None when they cannot be listed
        (star import or module __getattr__)."""
        if path not in self._names:
            self._names[path] = self._collect(self.parse(path))
        return self._names[path]

    @staticmethod
    def _collect(tree):
        names = set()
        # A stack, not recursion: upstream has expressions nested deeply enough
        # to overflow the interpreter's stack on some hosts.
        stack = [tree]
        while stack:
            for child in ast.iter_child_nodes(stack.pop()):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    names.add(child.name)
                elif isinstance(child, (ast.Import, ast.ImportFrom)):
                    for alias in child.names:
                        names.add(alias.asname or alias.name.split(".")[0])
                elif isinstance(child, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                    pass
                else:
                    if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                        names.add(child.id)
                    stack.append(child)
        for node in ast.walk(tree):
            if isinstance(node, ast.Global):
                names.update(node.names)
        return None if "*" in names or "__getattr__" in names else names


def imports_of(tree):
    """(node, guarded) for every import statement; guarded means it sits in a
    try block, where a failure is handled by the code itself."""
    found = []
    stack = [(tree, False)]
    while stack:
        node, guarded = stack.pop()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                found.append((child, guarded))
            elif isinstance(child, ast.Try):
                stack.append((ast.Module(body=child.body, type_ignores=[]), True))
                rest = child.handlers + child.orelse + child.finalbody
                stack.append((ast.Module(body=rest, type_ignores=[]), guarded))
            elif isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case)):
                stack.append((child, guarded))
    return sorted(found, key=lambda item: item[0].lineno)


def check_imports(root, fork):
    tree = Tree(root)
    touched = set(fork) | set(PATCHED)
    before = len(failures)

    for rel in sorted(touched):
        if rel.endswith(".py"):
            try:
                tree.parse(root / rel)
            except SyntaxError as error:
                fail(f"{rel}: does not parse: {error}")
    if len(failures) > before:
        return
    ok(f"{len(touched)} fork and patched files parse")

    checked = 0
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel.startswith(("test/", "migrations/")) or "__pycache__" in path.parts:
            continue
        try:
            module = tree.parse(path)
        except SyntaxError:
            continue  # an upstream file this interpreter cannot parse is not ours to judge
        package = [PACKAGE] + list(path.relative_to(root).parent.parts)
        for node, guarded in imports_of(module):
            if guarded:
                continue
            if isinstance(node, ast.Import):
                targets = [(alias.name, None) for alias in node.names]
            else:
                if node.level:
                    base = package[: len(package) - node.level + 1]
                    dotted = ".".join(base + ([node.module] if node.module else []))
                else:
                    dotted = node.module or ""
                targets = [(dotted, alias.name) for alias in node.names]
            for dotted, name in targets:
                if dotted != PACKAGE and not dotted.startswith(PACKAGE + "."):
                    continue
                where = f"{rel}:{node.lineno}"
                target = tree.module_path(dotted)
                target_rel = target.relative_to(root).as_posix() if target else None
                if rel not in touched and target_rel not in touched:
                    # Upstream importing upstream is upstream's business, unless the
                    # module is gone, which can only be the fork's doing.
                    if target is not None:
                        continue
                checked += 1
                if target is None:
                    fail(f"{where} imports {dotted}, which is not in the image")
                    continue
                if name is None or name == "*" or target.is_dir():
                    continue
                if tree.module_path(f"{dotted}.{name}") is not None:
                    continue
                try:
                    defined = tree.names(target)
                except SyntaxError:
                    continue
                if defined is not None and name not in defined:
                    fail(f"{where} imports {name} from {dotted}, but {target_rel} does not define it")
    if len(failures) == before:
        ok(f"{checked} imports between fork files and the rest of the backend resolve")


# 4 and 5. The real import ----------------------------------------------------


def check_app(root, fork):
    os.environ.setdefault("WEBUI_SECRET_KEY", "check-only")
    sys.path.insert(0, str(root.parent))
    captured = io.StringIO()
    modules = [f"{PACKAGE}.main"]
    for rel in fork:
        if rel.endswith(".py"):
            parts = rel[:-3].split("/")
            if parts[-1] == "__init__":
                parts.pop()
            modules.append(".".join([PACKAGE] + parts))
    current = None
    try:
        # The app logs its whole start banner on import; keep it unless something breaks.
        with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
            for current in modules:
                importlib.import_module(current)
    except BaseException:
        print(captured.getvalue()[-3000:])
        traceback.print_exc()
        fail(f"import {current} raised (traceback above)")
        return
    ok(f"open_webui.main and {len(modules) - 1} fork modules import")

    import inspect

    main = sys.modules[f"{PACKAGE}.main"]
    before = len(failures)
    paths = [getattr(route, "path", "") for route in main.app.routes]
    for module, prefix, _ in ALL_ROUTERS:
        if not any(path == prefix or path.startswith(prefix + "/") for path in paths):
            fail(f"no route registered under {prefix} (router {module})")
    for name in CONFIG_NAMES:
        if not hasattr(main.app.state.config, name):
            fail(f"app.state.config has no {name}")
    if SCHEDULER_START.strip() not in inspect.getsource(main.lifespan):
        fail("the lifespan hook does not start the scheduler loop")
    if len(failures) == before:
        ok(f"{len(ALL_ROUTERS)} fork routers registered, {len(CONFIG_NAMES)} settings on app.state.config, scheduler started from lifespan")


def run(argv):
    static_only = "--static" in argv
    args = [arg for arg in argv if arg != "--static"]
    if len(args) != 1:
        sys.exit(__doc__)
    root = pathlib.Path(args[0]).resolve()
    fork = overlay_backend.fork_files(root)
    check_patched_lines(root)
    check_imports(root, fork)
    if not static_only and not failures:
        check_app(root, fork)
    if failures:
        print(f"check_image: {len(failures)} check(s) failed")
        return 1
    print("check_image: all checks passed" + (" (static only)" if static_only else ""))
    return 0


if __name__ == "__main__":
    code = run(sys.argv[1:])
    sys.stdout.flush()
    # The imported app leaves threads behind; leave without waiting for them.
    os._exit(code)
