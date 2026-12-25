"""Probe a running copy of the app from inside its own container.

    docker exec <container> python3 -B /src/scripts/smoke_image.py

Started by scripts/test_image.sh --boot. It asks the server on 127.0.0.1:8080
for /health, and then for one route of each fork router without signing in.
A registered route answers 401 or 403 with JSON. A route that is not
registered falls through to the single-page app and answers 200 with HTML, so
a plain "is it 200" check would pass exactly when the router is missing.

Standard library only.
"""

import ast
import json
import pathlib
import sys
import urllib.error
import urllib.request

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import patch_upstream  # noqa: E402

BASE = "http://127.0.0.1:8080"
ROUTERS_DIR = pathlib.Path("/app/backend/open_webui/routers")


def first_plain_route(module):
    """(method, path) of the first route of a router that has no path parameter."""
    tree = ast.parse((ROUTERS_DIR / f"{module}.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Attribute)
                and isinstance(decorator.func.value, ast.Name)
                and decorator.func.value.id == "router"
                and decorator.func.attr in ("get", "post")
                and decorator.args
                and isinstance(decorator.args[0], ast.Constant)
                and isinstance(decorator.args[0].value, str)
                and "{" not in decorator.args[0].value
            ):
                return decorator.func.attr.upper(), decorator.args[0].value
    return None


def fetch(method, url):
    data = b"{}" if method == "POST" else None
    request = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.headers.get("content-type", ""), response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get("content-type", ""), error.read()


failed = 0
status, _, body = fetch("GET", f"{BASE}/health")
if status == 200 and json.loads(body).get("status") is True:
    print("ok    /health")
else:
    failed += 1
    print(f"FAIL  /health answered {status}")

for module, prefix, _ in patch_upstream.ROUTERS + [patch_upstream.SCHEDULED_JOBS]:
    route = first_plain_route(module)
    if route is None:
        print(f"note  {prefix}: no route without a path parameter to probe")
        continue
    method, path = route
    url = prefix + path
    status, content_type, _ = fetch(method, BASE + url)
    if "text/html" in content_type:
        failed += 1
        print(f"FAIL  {method} {url} answered with the web page ({status}): the route is not registered")
    elif status in (401, 403) and "json" in content_type:
        print(f"ok    {method} {url} is registered (asks for sign-in: {status})")
    elif status < 500:
        print(f"ok    {method} {url} is registered ({status})")
    else:
        failed += 1
        print(f"FAIL  {method} {url} answered {status}")

sys.exit(1 if failed else 0)
