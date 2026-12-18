# -*- coding: utf-8 -*-
"""命令行工具：hikvx500 discover / grab / features / info。"""

import argparse
import sys
import time

from .camera import VX500Camera
from .discovery import discover
from .errors import VX500Error

DEFAULT_HOST = None   # None = 自动发现第一台相机


def cmd_discover(args):
    print("Scanning for VX500 cameras...")
    devs = discover(timeout=args.timeout)
    if not devs:
        print("No camera found.")
        return 1
    for i, d in enumerate(devs):
        print("[%d] %s" % (i, d))
        if d.raw:
            print("    raw: %s" % d.raw[:64].hex())
    return 0


def _camera(args):
    return VX500Camera(args.host, user=args.user, password=args.password,
                       timeout=args.timeout)


def cmd_info(args):
    cam = _camera(args)
    try:
        cam.open()
        print("Host       :", cam.host)
        print("Open       :", cam.is_open)
        print("GenICam    :", "loaded (%d nodes)" % len(cam.genicam) if cam.genicam else "NOT loaded")
        print("Width/Height:", cam.width, "x", cam.height)
        return 0
    except VX500Error as e:
        print("ERROR:", e, file=sys.stderr)
        return 1
    finally:
        cam.close()


def cmd_features(args):
    cam = _camera(args)
    try:
        cam.open()
        feats = cam.features(args.type)
        if args.name:
            feats = [f for f in feats if args.name.lower() in f.name.lower()]
        for f in feats:
            print(f)
        print("--- total %d ---" % len(feats))
        return 0
    except VX500Error as e:
        print("ERROR:", e, file=sys.stderr)
        return 1
    finally:
        cam.close()


def cmd_grab(args):
    cam = _camera(args)
    try:
        cam.open()
        print("Grabbing %d frame(s) from %s..." % (args.count, cam.host))
        frames = cam.grab_many(count=args.count, timeout=args.grab_timeout)
        if not frames:
            print("No frame received.", file=sys.stderr)
            return 1
        prefix = args.output or "vx500"
        for f in frames:
            path = "%s_%d.jpg" % (prefix, f.index)
            f.save(path)
            print("Saved %s (%dx%d, %d bytes)" % (path, f.width, f.height, len(f)))
        return 0
    except VX500Error as e:
        print("ERROR:", e, file=sys.stderr)
        return 1
    finally:
        cam.close()


def main(argv=None):
    p = argparse.ArgumentParser(prog="hikvx500", description="Hikrobot VX500 camera control")
    p.add_argument("--version", action="version", version="hikvx500 1.0.0")
    sub = p.add_subparsers(dest="cmd")

    def _auth(p):
        p.add_argument("--user", default=None,
                       help="login user (default: env HIKVX500_USER or Admin)")
        p.add_argument("--password", default=None,
                       help="login password (default: env HIKVX500_PASSWORD)")

    pd = sub.add_parser("discover", help="discover cameras on network")
    pd.add_argument("--timeout", type=float, default=2.0)
    pd.set_defaults(func=cmd_discover)

    pi = sub.add_parser("info", help="show camera info")
    pi.add_argument("host", nargs="?", default=DEFAULT_HOST)
    pi.add_argument("--timeout", type=float, default=1.0)
    _auth(pi)
    pi.set_defaults(func=cmd_info)

    pf = sub.add_parser("features", help="list controllable GenICam features")
    pf.add_argument("host", nargs="?", default=DEFAULT_HOST)
    pf.add_argument("--type", choices=["Integer", "Float", "Enumeration", "Boolean", "Command"])
    pf.add_argument("--name", help="filter by name substring")
    pf.add_argument("--timeout", type=float, default=1.0)
    _auth(pf)
    pf.set_defaults(func=cmd_features)

    pg = sub.add_parser("grab", help="grab JPEG frame(s)")
    pg.add_argument("host", nargs="?", default=DEFAULT_HOST)
    pg.add_argument("-c", "--count", type=int, default=1)
    pg.add_argument("-o", "--output", help="output path prefix")
    pg.add_argument("--timeout", type=float, default=1.0)
    pg.add_argument("--grab-timeout", type=float, default=5.0)
    _auth(pg)
    pg.set_defaults(func=cmd_grab)

    args = p.parse_args(argv)
    if not args.cmd:
        p.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
