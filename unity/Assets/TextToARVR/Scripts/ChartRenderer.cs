// Renders a UnityChart (bar or line) with a pre-instantiated object pool (the design from the
// original project: a fixed pool of bars/points, unused ones scaled to zero).
// Chart space: X across `width`, Y up to `height` (metres), series in depth rows.
// NOTE: not compiled in this repository's CI - open in Unity 2022.3+ and test.
using System.Collections.Generic;
using UnityEngine;

namespace TextToARVR
{
    public class ChartRenderer : MonoBehaviour
    {
        public int poolSize = 60;
        public float width = 1.2f, height = 0.7f, barDepth = 0.08f;
        public Material baseMaterial;            // any lit material; colour is set per object
        public Color[] palette = {
            new Color(0.31f, 0.47f, 0.65f), new Color(0.95f, 0.56f, 0.17f), new Color(0.35f, 0.63f, 0.31f),
            new Color(0.88f, 0.34f, 0.35f), new Color(0.46f, 0.72f, 0.70f), new Color(0.93f, 0.79f, 0.28f) };

        readonly List<GameObject> _bars = new List<GameObject>();
        readonly List<GameObject> _labels = new List<GameObject>();
        readonly List<LineRenderer> _lines = new List<LineRenderer>();
        TextMesh _title;

        void Awake()
        {
            for (int i = 0; i < poolSize; i++)
            {
                var b = GameObject.CreatePrimitive(PrimitiveType.Cube);
                b.name = "pooled-" + i;
                b.transform.SetParent(transform, false);
                if (baseMaterial) b.GetComponent<Renderer>().material = new Material(baseMaterial);
                b.SetActive(false);
                _bars.Add(b);
                _labels.Add(MakeText("label-" + i, 0.02f));
            }
            _title = MakeText("title", 0.035f).GetComponent<TextMesh>();
        }

        GameObject MakeText(string n, float size)
        {
            var go = new GameObject(n);
            go.transform.SetParent(transform, false);
            var tm = go.AddComponent<TextMesh>();
            // A TextMesh made from code has no font and renders nothing: use Unity's built-in one.
            var font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
            tm.font = font;
            go.GetComponent<MeshRenderer>().sharedMaterial = font.material;
            tm.characterSize = size; tm.fontSize = 48; tm.anchor = TextAnchor.MiddleCenter; tm.color = Color.white;
            go.SetActive(false);
            return go;
        }

        public UnityChart Current { get; private set; }
        public event System.Action<UnityChart> Rendered;

        public void Render(UnityChart c)
        {
            Current = c;
            foreach (var b in _bars) b.SetActive(false);
            foreach (var l in _labels) l.SetActive(false);
            foreach (var l in _lines) l.gameObject.SetActive(false);
            if (c.series == null || c.series.Length == 0 || c.labels == null || c.labels.Length == 0) return;

            _title.text = c.title; _title.transform.localPosition = new Vector3(0, height + 0.1f, 0);
            _title.gameObject.SetActive(true);

            float max = 0f, min = 0f;
            foreach (var s in c.series) for (int i = 0; i < s.values.Length; i++)
                if (!s.missing[i]) { max = Mathf.Max(max, s.values[i]); min = Mathf.Min(min, s.values[i]); }
            float range = Mathf.Max(max - min, 1e-6f);
            int n = c.labels.Length;
            float slot = width / n;
            int used = 0;
            for (int si = 0; si < c.series.Length; si++)
            {
                var s = c.series[si];
                float z = (si - (c.series.Length - 1) / 2f) * barDepth * 1.5f;
                var color = palette[si % palette.Length];
                var pts = new List<Vector3>();
                for (int i = 0; i < n && used < poolSize; i++)
                {
                    if (s.missing[i]) continue;
                    float x = -width / 2 + slot * (i + 0.5f);
                    float y0 = (0 - min) / range * height, y1 = (s.values[i] - min) / range * height;
                    var go = _bars[used++];
                    go.SetActive(true);
                    var cp = go.GetComponent<ChartPoint>();
                    if (cp == null) cp = go.AddComponent<ChartPoint>();  // not "??": Unity overrides == for destroyed objects
                    cp.seriesIndex = si; cp.pointIndex = i; cp.value = s.values[i];
                    cp.label = c.labels[i]; cp.seriesName = s.name;
                    go.GetComponent<Renderer>().material.color = color;
                    if (c.chart_type == "line")
                    {
                        go.transform.localScale = Vector3.one * 0.03f;
                        go.transform.localPosition = new Vector3(x, y1, z);
                        pts.Add(go.transform.localPosition);
                    }
                    else
                    {
                        float h = Mathf.Max(Mathf.Abs(y1 - y0), 0.002f);
                        go.transform.localScale = new Vector3(Mathf.Min(slot * 0.7f, 0.12f), h, barDepth);
                        go.transform.localPosition = new Vector3(x, Mathf.Min(y0, y1) + h / 2, z);
                    }
                    if (si == 0) ShowLabel(i, c.labels[i], new Vector3(x, -0.04f, z + barDepth));
                }
                if (c.chart_type == "line" && pts.Count > 1) DrawLine(si, pts, color);
            }
            Rendered?.Invoke(c);
        }

        /// <summary>Change one value locally (e.g. from VR) and redraw.</summary>
        public void SetValue(int series, int point, float value)
        {
            if (Current == null) return;
            Current.series[series].values[point] = value;
            Current.series[series].missing[point] = false;
            Render(Current);
        }

        void ShowLabel(int i, string text, Vector3 pos)
        {
            if (i >= _labels.Count) return;
            var l = _labels[i];
            l.GetComponent<TextMesh>().text = text.Length > 12 ? text.Substring(0, 11) + "…" : text;
            l.transform.localPosition = pos;
            l.SetActive(true);
        }

        void DrawLine(int index, List<Vector3> pts, Color color)
        {
            while (_lines.Count <= index)
            {
                var go = new GameObject("line-" + _lines.Count);
                go.transform.SetParent(transform, false);
                var lr = go.AddComponent<LineRenderer>();
                lr.useWorldSpace = false; lr.widthMultiplier = 0.01f;
                lr.material = baseMaterial ? new Material(baseMaterial) : new Material(Shader.Find("Sprites/Default"));
                _lines.Add(lr);
            }
            var line = _lines[index];
            line.gameObject.SetActive(true);
            line.positionCount = pts.Count;
            line.SetPositions(pts.ToArray());
            line.material.color = color;
        }
    }
}
