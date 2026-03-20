# food_320

전주시 모범식당 지도 앱 프로젝트 초기 구조입니다.

## 구조

- `frontend`: Streamlit 앱
- `backend`: FastAPI 백엔드 + sqlite3

## uv 기준 초기화/실행 (로컬에 uv 설치 후)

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

