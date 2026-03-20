# Backend (FastAPI)

## Run

```powershell
uv sync
uv run uvicorn app.main:app --reload
```

## Swagger/OpenAPI

- Swagger UI: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`
- OpenAPI JSON: `http://localhost:8000/openapi.json`

## API Key Health Check

```powershell
curl http://localhost:8000/health
```

Example response:

```json
{
  "status": "ok",
  "public_data_api_key_configured": true,
  "public_data_allowed_hosts": ["apis.data.go.kr"]
}
```

## Public Data Ping Test

Use a request URL from public data portal docs:

```powershell
curl "http://localhost:8000/public-data/ping?url=https://apis.data.go.kr/..."
```

## Tests

```powershell
uv run python -m unittest discover -s tests
```
