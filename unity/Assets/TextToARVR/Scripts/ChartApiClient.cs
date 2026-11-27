// Polls the Django backend for the latest chart and hands it to a ChartRenderer.
// Endpoint: GET {baseUrl}/api/unity/latest/  (flat JSON that JsonUtility can parse).
// NOTE: written against Unity 2022.3 APIs but not compiled in this repository's CI.
using System;
using System.Collections;
using UnityEngine;
using UnityEngine.Networking;

namespace TextToARVR
{
    [Serializable]
    public class UnitySeries
    {
        public string name;
        public float[] values;
        public bool[] missing;
    }

    [Serializable]
    public class UnityChart
    {
        public int id;
        public string title;
        public string chart_type;   // "bar" | "line"
        public string x_label;
        public string y_label;
        public string[] labels;
        public UnitySeries[] series;
        public string updated;
    }

    public class ChartApiClient : MonoBehaviour
    {
        [Tooltip("Address of the Django server as seen from the device, e.g. http://192.168.1.20:8000")]
        public string baseUrl = "http://192.168.1.20:8000";
        [Tooltip("0 = always show the latest chart")]
        public int chartId = 0;
        public float pollSeconds = 3f;
        public ChartRenderer chartRenderer;

        string _lastStamp = "";

        IEnumerator Start()
        {
            while (true)
            {
                yield return Fetch();
                yield return new WaitForSeconds(pollSeconds);
            }
        }

        /// <summary>Save edited values back to Django (PUT /api/visualizations/{id}/).</summary>
        public void Save(UnityChart chart, System.Action<bool> done = null) => StartCoroutine(SaveRoutine(chart, done));

        IEnumerator SaveRoutine(UnityChart chart, System.Action<bool> done)
        {
            // Build JSON by hand: JsonUtility cannot write null for missing values.
            var sb = new System.Text.StringBuilder();
            sb.Append("{\"chart_type\":\"").Append(chart.chart_type).Append("\",\"series\":[");
            for (int s = 0; s < chart.series.Length; s++)
            {
                var se = chart.series[s];
                if (s > 0) sb.Append(',');
                sb.Append("{\"name\":").Append(JsonString(se.name)).Append(",\"values\":[");
                for (int i = 0; i < se.values.Length; i++)
                {
                    if (i > 0) sb.Append(',');
                    sb.Append(se.missing[i] ? "null" : se.values[i].ToString(System.Globalization.CultureInfo.InvariantCulture));
                }
                sb.Append("]}");
            }
            sb.Append("]}");
            string url = baseUrl.TrimEnd('/') + $"/api/visualizations/{chart.id}/";
            using (var req = new UnityWebRequest(url, "PUT"))
            {
                req.uploadHandler = new UploadHandlerRaw(System.Text.Encoding.UTF8.GetBytes(sb.ToString()));
                req.downloadHandler = new DownloadHandlerBuffer();
                req.SetRequestHeader("Content-Type", "application/json");
                yield return req.SendWebRequest();
                bool ok = req.result == UnityWebRequest.Result.Success;
                if (!ok) Debug.LogWarning($"[TextToARVR] save failed: {req.error} {req.downloadHandler.text}");
                else _lastStamp = "";  // pick up the server copy on the next poll
                done?.Invoke(ok);
            }
        }

        static string JsonString(string s) =>
            "\"" + (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";

        IEnumerator Fetch()
        {
            string path = chartId > 0 ? $"/api/unity/{chartId}/" : "/api/unity/latest/";
            using (var req = UnityWebRequest.Get(baseUrl.TrimEnd('/') + path))
            {
                req.timeout = 10;
                yield return req.SendWebRequest();
                if (req.result != UnityWebRequest.Result.Success)
                {
                    Debug.LogWarning($"[TextToARVR] {req.url}: {req.error}");
                    yield break;
                }
                UnityChart chart;
                try { chart = JsonUtility.FromJson<UnityChart>(req.downloadHandler.text); }
                catch (Exception e) { Debug.LogError("[TextToARVR] bad JSON: " + e.Message); yield break; }
                string stamp = chart.id + "|" + chart.updated;
                if (stamp == _lastStamp) yield break;   // nothing new
                _lastStamp = stamp;
                if (chartRenderer != null) chartRenderer.Render(chart);
            }
        }
    }
}
