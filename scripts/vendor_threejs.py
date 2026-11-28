"""Download three.js once so the web app works completely offline afterwards.

    python scripts/vendor_threejs.py

Saves three.module.js and the add-ons the viewer uses (OrbitControls and the
XR controller models) into webapp/core/static/vendor/three/.  The Django templates
switch to this local copy automatically (see core/context_processors.py).
"""
import sys
import urllib.request
from pathlib import Path

VERSION = "0.160.0"
BASE = f"https://cdn.jsdelivr.net/npm/three@{VERSION}"
FILES = {
    "build/three.module.js": "three.module.js",
    "examples/jsm/controls/OrbitControls.js": "addons/controls/OrbitControls.js",
    # controller 3D models in VR/AR (the models themselves are fetched online when available)
    "examples/jsm/webxr/XRControllerModelFactory.js": "addons/webxr/XRControllerModelFactory.js",
    "examples/jsm/loaders/GLTFLoader.js": "addons/loaders/GLTFLoader.js",
    "examples/jsm/utils/BufferGeometryUtils.js": "addons/utils/BufferGeometryUtils.js",
    "examples/jsm/libs/motion-controllers.module.js": "addons/libs/motion-controllers.module.js",
}
DEST = Path(__file__).resolve().parents[1] / "webapp" / "core" / "static" / "vendor" / "three"


def main() -> int:
    for src, dst in FILES.items():
        out = DEST / dst
        out.parent.mkdir(parents=True, exist_ok=True)
        print(f"downloading {src} ...")
        try:
            with urllib.request.urlopen(f"{BASE}/{src}", timeout=60) as r:
                out.write_bytes(r.read())
        except OSError as exc:
            print(f"failed: {exc}")
            return 1
        print(f"  -> {out.relative_to(DEST.parents[4])} ({out.stat().st_size // 1024} KB)")
    print("done: the viewer now loads three.js locally")
    return 0


if __name__ == "__main__":
    sys.exit(main())
