// VR / AR interaction for the Unity client (XR Interaction Toolkit 2.x, Unity 2022.3 LTS).
// - Hover a bar/point with a controller ray -> floating tooltip with label and value.
// - Select (trigger) -> that bar/point becomes the "selected" one.
// - IncreaseSelected / DecreaseSelected / SaveToServer / ToggleChartType can be wired to
//   world-space UI buttons or to input actions (see the README steps).
// Uses XRSimpleInteractable, added at runtime to every pooled bar/point.
using UnityEngine;
using UnityEngine.XR.Interaction.Toolkit;

namespace TextToARVR
{
    public class ChartInteraction : MonoBehaviour
    {
        public ChartRenderer chartRenderer;
        public ChartApiClient apiClient;
        public float step = 1f;
        [Tooltip("Optional: a TextMesh shown above the hovered/selected bar")]
        public TextMesh tooltip;

        ChartPoint _selected;
        ChartPoint _hovered;

        void OnEnable() { if (chartRenderer) chartRenderer.Rendered += OnRendered; }
        void OnDisable() { if (chartRenderer) chartRenderer.Rendered -= OnRendered; }

        void OnRendered(UnityChart chart)
        {
            foreach (var cp in chartRenderer.GetComponentsInChildren<ChartPoint>(true))
            {
                var inter = cp.GetComponent<XRSimpleInteractable>();
                if (inter != null) continue;               // already wired (pool objects are reused)
                inter = cp.gameObject.AddComponent<XRSimpleInteractable>();
                var target = cp;
                inter.hoverEntered.AddListener(_ => { _hovered = target; ShowTooltip(target); });
                inter.hoverExited.AddListener(_ => { if (_hovered == target) _hovered = null; ShowTooltip(_selected); });
                inter.selectEntered.AddListener(_ => Select(target));
            }
            if (_selected != null && !_selected.gameObject.activeInHierarchy) _selected = null;
            ShowTooltip(_hovered != null ? _hovered : _selected);
        }

        public void Select(ChartPoint cp)
        {
            _selected = cp;
            ShowTooltip(cp);
        }

        public void IncreaseSelected() => Nudge(+step);
        public void DecreaseSelected() => Nudge(-step);

        void Nudge(float delta)
        {
            if (_selected == null || chartRenderer.Current == null) return;
            int s = _selected.seriesIndex, p = _selected.pointIndex;
            float v = chartRenderer.Current.series[s].values[p] + delta;
            chartRenderer.SetValue(s, p, v);   // re-renders; pooled objects keep their ChartPoint
            foreach (var cp in chartRenderer.GetComponentsInChildren<ChartPoint>())
                if (cp.seriesIndex == s && cp.pointIndex == p) { _selected = cp; break; }
            ShowTooltip(_selected);
        }

        public void ToggleChartType()
        {
            var c = chartRenderer.Current;
            if (c == null) return;
            c.chart_type = c.chart_type == "line" ? "bar" : "line";
            chartRenderer.Render(c);
        }

        public void SaveToServer()
        {
            if (apiClient != null && chartRenderer.Current != null)
                apiClient.Save(chartRenderer.Current, ok => Debug.Log(ok ? "[TextToARVR] saved" : "[TextToARVR] save failed"));
        }

        void ShowTooltip(ChartPoint cp)
        {
            if (tooltip == null) return;
            tooltip.gameObject.SetActive(cp != null);
            if (cp == null) return;
            float v = chartRenderer.Current != null ? chartRenderer.Current.series[cp.seriesIndex].values[cp.pointIndex] : cp.value;
            tooltip.text = $"{cp.seriesName}\n{cp.label}: {v:N2}";
            var b = cp.GetComponent<Renderer>().bounds;
            tooltip.transform.position = new Vector3(b.center.x, b.max.y + 0.06f, b.center.z);
            if (Camera.main != null)
                tooltip.transform.rotation = Quaternion.LookRotation(tooltip.transform.position - Camera.main.transform.position);
        }
    }
}
