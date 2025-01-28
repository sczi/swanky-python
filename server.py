import ast
import asyncio
import os
import sys
from typing import Any

import sexpdata
from sexpdata import Symbol


presentations: list[Any] = []


async def connection_info(module, writer):
    uname = os.uname()
    return {
        "pid": os.getpid(),
        "style": Symbol(":spawn"),
        "encoding": {"coding-systems": ["utf-8-unix", "iso-latin-1-unix"]},
        "lisp-implementation": {
            "type": "PYTHON",
            "name": "python",
            "version": sys.version,
            "program": sys.executable,
        },
        "machine": {
            "instance": uname.nodename,
            "type": uname.machine,
            "version": uname.version,
        },
        "modules": list(sys.modules.keys()),
        "package": {"name": __name__, "prompt": ">>>"},
        "version": "2.31.git",
    }


async def create_repl(target, module, writer):
    # target is always nil
    # package name, abbreviated package name for prompt
    # TODO: nicer name instead of __main__
    return [__name__, __name__]


async def listener_eval(string, module, writer):
    # TODO: redirect stdout
    # with contextlib.redirect_stdout(io.StringIO()) as f:
    #   result = _eval(text,tmp_file)
    #   io_output = f.getvalue()
    # TODO:
    # (:presentation-start 3 :repl-result)
    # (:write-string "\"asdf\"" :repl-result)
    # (:presentation-end 3 :repl-result)
    dict = sys.modules[module].__dict__
    last_expr, result = None, None

    try:
        parsed = ast.parse(string, '<repl>')
        if parsed.body and isinstance(parsed.body[-1], ast.Expr):
            last_expr = parsed.body.pop()
        exec(compile(parsed, '<repl>', 'exec'), dict)
        if last_expr:
            result = eval(compile(ast.Expression(last_expr.value), '<repl>', 'eval'), dict)
    # TODO: catch all?
    except Exception as e:
        result = e

    if result is not None:
        presentation_id = len(presentations)
        presentations.append(result)
        await swank_send(writer, [Symbol(':presentation-start'),
                                  presentation_id,
                                  Symbol(':repl-result')])
        await swank_send(writer, [Symbol(':write-string'), str(result), Symbol(':repl-result')])
        await swank_send(writer, [Symbol(':presentation-end'),
                                  presentation_id,
                                  Symbol(':repl-result')])
        await swank_send(writer, [Symbol(':write-string'), '\n', Symbol(':repl-result')])


# TODO: decorator for this
swank_functions = {
    "swank:connection-info": connection_info,
    "swank-repl:create-repl": create_repl,
    "swank-repl:listener-eval": listener_eval,
}


async def swank_send(writer, data):
    encoded = sexpdata.dumps(data).encode()
    print("sending", encoded)
    writer.write(f"{len(encoded):06x}".encode())
    writer.write(encoded)


async def handle_client(reader, writer):
    while length := await reader.read(6):
        length = int(length.decode(), 16)
        msg = await reader.read(length)
        # TODO: proper logging
        print(f"got {msg}")
        msg = sexpdata.loads(msg.decode())
        if msg[0] == Symbol(":emacs-rex"):
            form, module, _thread, id = msg[1:]
            # uses slime-current-package and slime-current-thread
            # TODO: support :repl-thread
            # TODO: use package and thread

            function, *args = form
            # TODO: spawn thread? or something non blocking
            if f := swank_functions.get(function.value()):
                response = await f(*args, module=module, writer=writer)
            else:
                print(f"unrecognized function: {form}")
                response = None

            await swank_send(writer, [Symbol(":return"), {"ok": response}, id])
        else:
            print(f"unrecognized message: {msg}")


async def start_server():
    # TODO: don't be server, just accept one connection
    # also don't be async
    server = await asyncio.start_server(
        handle_client, "127.0.0.1", "8000", reuse_address=True
    )
    async with server:
        await server.serve_forever()


asyncio.run(start_server())
