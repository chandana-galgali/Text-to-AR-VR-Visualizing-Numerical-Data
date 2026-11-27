// Data carried by every pooled bar / point so interaction scripts know what was hit.
using UnityEngine;

namespace TextToARVR
{
    public class ChartPoint : MonoBehaviour
    {
        public int seriesIndex;
        public int pointIndex;
        public float value;
        public string label;
        public string seriesName;
    }
}
