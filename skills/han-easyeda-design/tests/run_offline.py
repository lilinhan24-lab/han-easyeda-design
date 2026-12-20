"""Run Python checks and Node CLI mocks locally, with optional read-only archives."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("rp2040", "stm32", "n647"):
        parser.add_argument("--"+name, type=Path, help="original trial directory")
    parser.add_argument("--no-skips", action="store_true", help="require all three original archives and Node")
    args = parser.parse_args()
    if args.no_skips and not all((args.rp2040, args.stm32, args.n647)):
        parser.error("--no-skips needs --rp2040, --stm32 and --n647")
    for folder in (args.rp2040, args.stm32, args.n647):
        if folder and not folder.is_dir():
            parser.error(f"archive not found: {folder}")
    sys.dont_write_bytecode = True
    suite = unittest.defaultTestLoader.discover(str(HERE), pattern="test_*.py")
    # The standalone test scripts use these module settings for their own CLI
    # options. Share one archive per board, without changing the working tree.
    if args.rp2040:
        root = args.rp2040.resolve()
        sys.modules["test_rp2040_pcb"].FIXTURE = root
        for name in ("test_schematic","test_roles"):
            sys.modules[name].EVIDENCE = root/"evidence"
        for name in ("test_assembly","test_roles","test_transfer"):
            sys.modules[name].RECHECK = root/"recheck-20261212"
    if args.n647:
        sys.modules["test_n647_replay"].CASE = args.n647.resolve()
        sys.modules["test_transfer"].N647 = args.n647.resolve()
        sys.modules["test_reference_input"].FIXTURE = args.n647.resolve()
    if args.stm32:
        sys.modules["test_stm32_replay"].FIXTURE = args.stm32.resolve()
    result = unittest.TextTestRunner().run(suite)
    for test, reason in result.skipped:
        print(f"SKIP {test.id()}: {reason}", file=sys.stderr)
    node = shutil.which("node")
    if not node:
        print("SKIP CLI mocks: Node.js was not found", file=sys.stderr)
    elif subprocess.run([node, "--test", *(str(test) for test in sorted(HERE.glob("test_*.js")))], cwd=HERE.parent).returncode:
        return 1
    return int(not result.wasSuccessful() or (args.no_skips and (not node or bool(result.skipped))))


if __name__ == "__main__":
    raise SystemExit(main())
