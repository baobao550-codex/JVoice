"""Vẽ jvoice.ico từ make_logo trong JVoice.pyw, để logo của exe và của app luôn giống nhau. Chỉ cần Pillow."""
import ast
import os

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "..", "JVoice.pyw"), encoding="utf-8") as f:
    tree = ast.parse(f.read())
tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ("make_logo", "save_icon")]
ns = {}
exec(compile(tree, "JVoice.pyw", "exec"), ns)
ns["save_icon"](os.path.join(HERE, "jvoice.ico"))
