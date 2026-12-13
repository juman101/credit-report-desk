"""CLI: serve (default) | eval | gen-samples DIR | gen-key | tick"""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else "serve"
    if cmd == "serve":
        import uvicorn

        port = int(args[1]) if len(args) > 1 else 8802
        uvicorn.run("creditdesk.app:create_app", factory=True, host="127.0.0.1", port=port)
        return 0
    if cmd == "eval":
        from .evaluate import format_eval, run_eval

        res = run_eval()
        print(format_eval(res))
        return 0 if res.fn == 0 and res.fp == 0 and res.decoys_flagged == 0 else 1
    if cmd == "gen-samples":
        from .samples import write_samples

        out = args[1] if len(args) > 1 else "samples"
        for p in write_samples(out):
            print(p)
        print(f"{out}/answer_key.json")
        return 0
    if cmd == "gen-key":
        from .crypto import new_key

        print(new_key())
        return 0
    if cmd == "tick":
        from .app import DEMO_WORKSPACE, create_app
        from .context import Context
        from . import services

        app = create_app(seed=False)
        db = app.state.SessionLocal()
        ctx = Context(workspace_id=DEMO_WORKSPACE, user_id="system", user_email="system", role="system", db=db,
                      base_url="")
        n = services.check_deadlines(ctx)
        db.commit()
        print(f"overdue alerts created: {n}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
