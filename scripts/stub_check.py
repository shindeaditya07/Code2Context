"""Phase 1.1 placeholder for checks built later. Loud on purpose: a stub must not read as a pass.

Usage: stub_check.py <target> <deliverable>
"""

import sys


def main() -> int:
    target, deliverable = sys.argv[1], sys.argv[2]
    print(f"[STUB] `make {target}` checks nothing yet; implemented in deliverable {deliverable}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
