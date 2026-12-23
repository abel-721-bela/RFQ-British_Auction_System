# Run the RFQ British Auction project

This is a small student project with a React/Vite frontend, a FastAPI backend, and PostgreSQL. Use pgAdmin to create and inspect the database.

## 1. Create a fresh database in pgAdmin

Because this simpler version uses a smaller schema, create a **new database** rather than reusing a database from the previous version.

1. Open pgAdmin and connect to your local PostgreSQL server.
2. Right-click **Databases** and choose **Create > Database**.
3. Name it `auction_student`.
4. Use your PostgreSQL login (often `postgres`) as the owner and save.

Tables are created automatically when the backend starts.

## 2. Run the backend

In PowerShell:

```powershell
cd backend
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Open `backend\.env` and set `DATABASE_URL` to match your local PostgreSQL username and password:

```dotenv
DATABASE_URL=postgresql+psycopg://postgres:YOUR_PASSWORD@localhost:5432/auction_student
CORS_ORIGINS=http://localhost:5173
```

If your password contains URL characters such as `@`, encode them in the URL (for example `@` as `%40`).

Continue in PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m app.seed
uvicorn app.main:app --reload
```

The API runs at `http://localhost:8000`. Open `http://localhost:8000/docs` to try its endpoints.

If PowerShell does not allow venv activation, use the interpreter directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m app.seed
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

The seed command creates one demo buyer, two demo suppliers, and an example auction with quotes. It prints a message and skips if users already exist.

## 3. Run the frontend

Open another PowerShell terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open the address printed by Vite (usually `http://localhost:5173`). Select a buyer or supplier to see that view. This is a demo user switcher, not password-based authentication.

## Try the assignment flow

1. Choose the buyer, create an RFQ, set start/close/forced-close times, choose X/Y and extension triggers, then invite suppliers.
2. Switch to an invited supplier and open the RFQ.
3. Submit a quote. Switch to another supplier and submit a lower quote.
4. Switch back to the buyer to see totals, ranks and the event history.
5. To test an extension, create an auction whose close is soon and submit a bid during its trigger window. The forced close remains the hard limit.

## Project files

- `backend/app/models.py` — database tables.
- `backend/app/api.py` — API endpoints.
- `backend/app/services.py` — quote calculation, ranking, extension and close rules.
- `backend/app/seed.py` — sample buyer, suppliers and auction.
- `frontend/src/App.jsx` — buyer/supplier pages and forms.
- `docs/ARCHITECTURE.md` — simple HLD, schema and auction rules.

Run backend tests:

```powershell
cd backend
python -m pytest
```

Build the frontend:

```powershell
cd frontend
npm run build
```

## PostgreSQL concurrency tests

The concurrency test module is [test_postgres_concurrency.py](./backend/tests/test_postgres_concurrency.py). It is skipped unless `POSTGRES_TEST_URL` is set. Run it against PostgreSQL only with a disposable test database:

```powershell
$env:POSTGRES_TEST_URL="postgresql+psycopg://postgres:YOUR_PASSWORD@localhost:5432/auction_student"
cd backend
python -m pytest tests/test_postgres_concurrency.py -v
Remove-Item Env:POSTGRES_TEST_URL
```

The tests cover simultaneous supplier bids, concurrent revisions and a bid/closure race. They create and remove records with a test-specific prefix.
