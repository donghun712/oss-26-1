# food_320

Initial project skeleton for a Jeonju restaurant map service.

## Structure

- `frontend`: Streamlit app
- `backend`: FastAPI backend + sqlite3

## Run Locally

```powershell
# frontend
cd frontend
uv sync
uv run streamlit run app.py

# backend
cd ../backend
uv sync
uv run uvicorn app.main:app --reload
```

Endpoints:

- Frontend: `http://localhost:8501`
- Backend: `http://localhost:8000`
- Backend Swagger: `http://localhost:8000/docs`
- Backend Health: `http://localhost:8000/health`

## Run with Docker

```powershell
cd C:\oss\food_320
docker compose up --build
```

Stop:

```powershell
docker compose down
```
