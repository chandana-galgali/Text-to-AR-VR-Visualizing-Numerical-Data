// AR placement (AR Foundation 5.x, Unity 2022.3 LTS): the chart appears ~1 m in front of
// the camera straight away, and tapping a detected plane moves it onto that plane.
// Put this on the XR Origin (which has ARRaycastManager + ARPlaneManager in the AR template)
// and drag the Chart object into `chart`.
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.XR.ARFoundation;
using UnityEngine.XR.ARSubsystems;
#if ENABLE_INPUT_SYSTEM
using UnityEngine.InputSystem;
#endif

namespace TextToARVR
{
    [RequireComponent(typeof(ARRaycastManager))]
    public class ARTapToPlace : MonoBehaviour
    {
        public Transform chart;
        public float chartScale = 0.4f;   // ~48 cm wide
        ARRaycastManager _raycaster;
        readonly List<ARRaycastHit> _hits = new List<ARRaycastHit>();
        bool _placedInFront;

        void Awake() => _raycaster = GetComponent<ARRaycastManager>();

        void Update()
        {
            var cam = Camera.main;
            if (chart == null || cam == null) return;
            if (!_placedInFront)
            {
                var fwd = Vector3.ProjectOnPlane(cam.transform.forward, Vector3.up).normalized;
                if (fwd.sqrMagnitude < 0.01f) fwd = Vector3.forward;
                chart.position = cam.transform.position + fwd * 1.0f + Vector3.down * 0.4f;
                chart.localScale = Vector3.one * chartScale;
                FaceCamera(cam);
                _placedInFront = true;
            }
            if (!TryGetTap(out Vector2 screen)) return;
            if (_raycaster.Raycast(screen, _hits, TrackableType.PlaneWithinPolygon))
            {
                // ignore taps that hit the chart itself (those are for selecting bars)
                if (Physics.Raycast(cam.ScreenPointToRay(screen), out var hit, 10f) && hit.transform.IsChildOf(chart)) return;
                chart.position = _hits[0].pose.position;
                FaceCamera(cam);
            }
        }

        void FaceCamera(Camera cam)
        {
            var look = cam.transform.position - chart.position;
            look.y = 0;
            if (look.sqrMagnitude > 1e-4f) chart.rotation = Quaternion.LookRotation(-look);
        }

        static bool TryGetTap(out Vector2 pos)
        {
#if ENABLE_INPUT_SYSTEM
            var ts = Touchscreen.current;
            if (ts != null && ts.primaryTouch.press.wasPressedThisFrame) { pos = ts.primaryTouch.position.ReadValue(); return true; }
            var m = Mouse.current;
            if (m != null && m.leftButton.wasPressedThisFrame) { pos = m.position.ReadValue(); return true; }
#else
            if (Input.touchCount > 0 && Input.GetTouch(0).phase == TouchPhase.Began) { pos = Input.GetTouch(0).position; return true; }
            if (Input.GetMouseButtonDown(0)) { pos = Input.mousePosition; return true; }
#endif
            pos = default;
            return false;
        }
    }
}
