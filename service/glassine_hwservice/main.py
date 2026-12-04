# SPDX-License-Identifier: GPL-2.0-or-later
"""glassine-handwriting-service: handwriting for apps (spec 004), one per session.

  glassine-handwriting-service [--socket PATH] [--pen-fd N]

The service interface on PATH (default $XDG_RUNTIME_DIR/glassine-handwriting/service); with
--pen-fd, the compositor's channel on that inherited socket (the compositor starts the
service with one end of a socket pair: nobody else can reach it). It leaves when the
compositor's channel closes; without one, on SIGTERM. One recognizer process (engine) serves
both and every app."""
import argparse
import asyncio
import os
import signal
import socket
import sys

from . import api, pen
from .engine import Engine, Error


def data_dir():
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "glassine", "handwriting")


async def languages(engine):
    """the readable languages (docs/recognizer.md, languages): the recognizer decides, by the
    models in its directory, so a language that is only a character model shows when the base
    model can write its letters; none when the recognizer can't be run"""
    try:
        return (await engine.cli("languages")).split()
    except (Error, OSError):
        return []


def make_features(engine):
    async def features():
        langs = await languages(engine)
        return {"neaten": bool(langs), "text": bool(langs), "regions": True,
                "letters": os.path.exists(os.path.join(data_dir(), "letters", "model")),
                "languages": langs}
    return features


def default_socket():
    run = os.environ.get("XDG_RUNTIME_DIR")
    if not run:
        sys.exit("glassine-handwriting-service: no XDG_RUNTIME_DIR")
    return os.path.join(run, "glassine-handwriting", "service")


def autograph_period():
    """seconds between Autograph's checks (GLASSINE_HANDWRITING_AUTOGRAPH_S, 0 none)"""
    try:
        return max(0.0, float(os.environ.get("GLASSINE_HANDWRITING_AUTOGRAPH_S", "1800")))
    except ValueError:
        return 1800.0


async def keep_autograph(engine, stop):
    """Autograph kept (spec 003 FR-009, FR-011): installed at start, then rebuilt in the
    background while charging once new samples changed the letter model. The recognizer's
    `font auto` does the work at the lowest priority and only while charging and idle."""
    period = autograph_period()
    while not stop.is_set():
        try:
            await engine.cli("font", "auto")
        except Exception as x:          # (the next round tries again)
            print("glassine-handwriting-service: font auto: %s" % x, file=sys.stderr)
        if not period:
            return
        try:
            await asyncio.wait_for(stop.wait(), period)
        except asyncio.TimeoutError:
            pass


async def amain(a):
    engine = Engine()
    features = make_features(engine)
    p = pen.Pen(engine, features)
    service = api.Api(engine, p, features)
    path = a.socket or default_socket()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    srv = None
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.connect(path)             # another service is there: it keeps the service socket
        print("glassine-handwriting-service: %s is in use" % path, file=sys.stderr)
    except OSError:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        srv = await asyncio.start_unix_server(service.serve, path, limit=1 << 24)
        os.chmod(path, 0o600)
    finally:
        probe.close()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sg in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sg, stop.set)
    if a.pen_fd is not None:
        sock = socket.socket(fileno=a.pen_fd)
        r, w = await asyncio.open_unix_connection(sock=sock, limit=1 << 24)

        async def run_pen():
            await p.serve(r, w)
            stop.set()                  # the compositor is gone: so is its session
        asyncio.ensure_future(run_pen())
    elif srv is None:
        return 1
    keeper = asyncio.ensure_future(keep_autograph(engine, stop))
    await stop.wait()
    keeper.cancel()
    if srv:
        srv.close()
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
    await engine.close()
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="glassine-handwriting-service")
    ap.add_argument("--socket")
    ap.add_argument("--pen-fd", type=int)
    a = ap.parse_args(argv)
    return asyncio.run(amain(a))
