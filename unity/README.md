# Unity client

A native Unity app (Android AR via AR Foundation, VR via the XR Interaction Toolkit) that shows the same charts as the WebXR viewer. It reads them from the Django API, and edits made in Unity are saved back.

Target: **Unity 2022.3 LTS**, AR Foundation 5.x, XR Interaction Toolkit 2.x.

| Script | Purpose |
|---|---|
| `ChartApiClient.cs` | Polls `GET /api/unity/latest/` (or `/api/unity/<id>/`) and re-renders when the chart changes. `Save()` sends edits with `PUT /api/visualizations/<id>/`. |
| `ChartRenderer.cs` | Object-pooled bar and line renderer (fixed pool; unused objects are hidden). |
| `ChartPoint.cs` | Data attached to each bar/point (series, index, value, label). |
| `ChartInteraction.cs` | XR hover tooltips, select, increase/decrease the selected value, bar↔line toggle, save. |
| `ARTapToPlace.cs` | AR: shows the chart in front of the camera at once; tapping a detected plane moves it there. |

The device fetches charts over HTTP, so start Django with `python manage.py runserver 0.0.0.0:8000` and set `baseUrl` to the computer's LAN address (or to the deployed HTTPS URL).
