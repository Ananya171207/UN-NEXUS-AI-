# Website and API

The browser uses the same origin as FastAPI. Both servers in the optional development setup support relative /api requests. Open /docs on the backend for the complete API schema.

| Area | Main requests |
| --- | --- |
| Overview and Settings | GET /api/health, /api/indicators/coverage, /api/events/status, /api/research/status |
| Research | POST /api/research/ask and GET /api/research/sources |
| Situation Room | GET /api/directory, /api/events, /api/countries/IND/profile, /api/countries/IND/insights and /api/events/{id}/insights |
| SDG Tracker | GET /api/countries/IND/sdg-signals |
| India vs World | GET /api/compare/indicators and /api/compare?countries=IND,USA |

## Example research request

Send this JSON to POST /api/research/ask. The UI builds this body automatically.

```json
{"question":"What are the SDGs?", "mode":"auto"}
```

Valid request modes are `auto`, `quick` and `research`. Omit the mode for Auto. Use the returned `conversation_id` to continue a conversation. The response includes `mode`, `answer`, `summary`, `sources`, `citations` and `research_metadata`. Local and quick replies use no citations. Research failures include `error.message` and a request ID. A missing provider configuration can be checked at /api/research/status.

The backend loads the dated World Bank snapshot at startup. /api/indicators/coverage lists its source, retrieval timestamp and global series. /api/countries/{country}/indicators/{code} uses saved global history for WLD where available. A failed country request may return its single saved observation with a source and retrieval timestamp.
