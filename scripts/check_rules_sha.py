"""Fail if business-rules.md changed without a version bump and lock update (BR-CC-02).

`--write` rewrites .rules_lock. Only use it on a feature/rules-<slug> branch after sign-off.
"""

import json
import sys

from rules_common import LOCK_FILE, rules_sha256, rules_version


def main(argv: list[str]) -> int:
    sha, version = rules_sha256(), rules_version()
    if "--write" in argv:
        LOCK_FILE.write_text(json.dumps({"version": version, "sha256": sha}, indent=2) + "\n")
        print(f"wrote {LOCK_FILE.name}: version={version!r}")
        return 0
    if not LOCK_FILE.exists():
        print("FAIL: .rules_lock is missing")
        return 1
    lock = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
    if lock["sha256"] == sha and lock["version"] == version:
        print(f"ok: business-rules.md matches lock ({version})")
        return 0
    if lock["sha256"] != sha and lock["version"] == version:
        print("FAIL: business-rules.md changed but its version was not bumped (BR-CC-02)")
    else:
        print("FAIL: .rules_lock does not match business-rules.md; update the lock (BR-CC-02)")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
