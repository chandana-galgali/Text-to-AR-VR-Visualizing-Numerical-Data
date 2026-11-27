"""Pick where the browser loads three.js from.

If ``scripts/vendor_threejs.py`` has been run, a local copy exists under
``core/static/vendor/three`` and the app works with no internet at all.
Otherwise three.js comes from the jsDelivr CDN.
"""
from pathlib import Path

from django.templatetags.static import static

THREE_VERSION = "0.160.0"
_LOCAL = Path(__file__).resolve().parent / "static" / "vendor" / "three" / "three.module.js"
_CDN = f"https://cdn.jsdelivr.net/npm/three@{THREE_VERSION}"


def threejs(request):
    if _LOCAL.exists():
        return {"three_module_url": static("vendor/three/three.module.js"),
                "three_addons_url": static("vendor/three/addons/"), "three_source": "local"}
    return {"three_module_url": f"{_CDN}/build/three.module.js",
            "three_addons_url": f"{_CDN}/examples/jsm/", "three_source": "cdn"}
