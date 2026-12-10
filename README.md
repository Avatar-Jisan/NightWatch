# NIGHT WATCH 
### AI-Powered Banking Transaction Monitoring & Fraud Detection Engine

NIGHT WATCH is a backend banking transaction monitoring system developed for the **BYTE CITY AI Hackathon – RUET CSE Fest 2K27**.

It evaluates banking events against a deterministic rule engine, processes transaction sequences, manages account states, and returns structured decisions through a REST API.

## Live API

**Base URL:** `https://YOUR-RENDER-URL.onrender.com`

- Health Check: `/health`
- API Documentation: `/docs`
- Decision Endpoint: `/decide`

## Key Features

- **Rule Engine:** Parses and evaluates transaction rules.
- **Fraud Detection:** Identifies suspicious banking activities using facts and calculated features.
- **Event Sequencing:** Handles event ordering, duplicate events, and out-of-order submissions.
- **Session Management:** Maintains isolated banking sessions.
- **Account Protection:** Supports transaction holds and account freezes.
- **Ledger Management:** Tracks account balances and transaction effects.
- **Analyst Verdicts:** Supports analyst decisions and related actions.
- **Input Validation:** Validates incoming requests and returns structured error responses.
- **Concurrency Handling:** Protects session operations against concurrent requests.

## Technology Stack

- Python
- FastAPI
- Uvicorn
- Pytest
- JSON-based REST API

## 📡 API Endpoints

### 1. Health Check

`GET /health`

Checks whether the API is operational.

Example response:

```json
{
  "status": "ok"
}
```

### 2. Transaction Decision

`POST /decide`

Accepts banking events and evaluates them against the configured rules and session state.

**Request:** JSON object containing the event information.

**Response:** Structured decision containing fields such as:

- `decision`
- `reason_codes`
- `matched_rules`
- `actions`

The exact response depends on the event and applicable rules.

## Running Locally

### Prerequisites
- Python 3.11+
- Git

### Installation

```bash
git clone YOUR_GITHUB_REPOSITORY_URL
cd NightWatchRepo
```

Create and activate a virtual environment:

**Windows:**
```powershell
python -m venv .venv
.venv\Scripts\activate
```

**Linux/macOS:**
```bash
python -m venv .venv
source .venv/bin/activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Start the server:

```bash
uvicorn app.main:application --host 0.0.0.0 --port 8000
```

The API will be available at:

`http://127.0.0.1:8000`

Interactive API documentation:

`http://127.0.0.1:8000/docs`

## 🧪 Running Tests

Run the automated test suite:

```bash
python -m pytest -v
```

## 📁 Project Structure

```text
NightWatchRepo/
├── app/
│   ├── api/
│   ├── banking/
│   ├── core/
│   ├── engine/
│   ├── models/
│   └── main.py
├── problem_set/
├── tests/
├── requirements.txt
└── README.md
```

## Team

**Project:** NIGHT WATCH  
**Event:** BYTE CITY AI Hackathon – RUET CSE Fest 2K27

**Team Members:**
- Abdulla Al Jisan
- Partha Chanda

##Notes

NIGHT WATCH is developed as a hackathon project. The API is intended for demonstration and evaluation purposes and is not a production banking security system.
