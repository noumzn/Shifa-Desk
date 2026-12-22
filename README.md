# Shifa Desk

An AI appointment assistant for clinics and labs. Patients log in with a phone code, then chat to register, book,
move or cancel appointments. The system sends reminders, offers freed slots to a waitlist, and hands every medical
question to human staff. Staff get a dashboard to mark attendance and track the **no-show rate**, the project's first metric.

**Status (17 Dec 2026):** web chat, OTP login, booking engine, reminders, waitlist, staff dashboard and emergency guard
work end to end and are covered by 27 tests. Real SMS/WhatsApp delivery and voice are not built yet.

## Features
**Patients**
- Phone number + 6-digit code login; first-time patients register (name, date of birth) in the same flow
- Chat in English, Urdu or Hinglish; replies stream in as they are written
- Tap-to-pick time slots, appointment cards with Reschedule and Cancel buttons
- Waitlist when nothing suitable is open

**Staff**
- Dashboard at `/staff`: today's appointments, urgent handoffs, attendance (Attended / No-show), weekly no-show trend

**Safety**
- The assistant never gives medical advice; medical questions create a handoff for staff
- Emergency keywords are caught by code before the LLM runs and show the emergency number
- The patient's identity comes from the login token, never from the model
- The AI has no tool to book, cancel or move appointments: those are buttons that call the API directly, so it can never claim a booking that did not happen

## Quick start (Windows or any OS)
```bash
uv sync --extra ollama          # or: --extra anthropic / --extra openai
copy .env.example .env          # macOS/Linux: cp .env.example .env
uv run pytest                   # 27 tests, no LLM needed
uv run uvicorn shifa_desk.api:app
```
- Patients: http://127.0.0.1:8000
- Staff: http://127.0.0.1:8000/staff (password from `STAFF_PASSWORD`)
- Terminal chat without OTP: `uv run python -m shifa_desk.cli`

Local models must support **tool calling** (for example `qwen2.5` or `llama3.1`; `gemma3` does not). Small local models
are slow on CPU. See the troubleshooting notes below.

## Configuration (`.env`)
| Variable | Purpose | Default |
|---|---|---|
| `LLM_MODEL` | `<provider>:<model>`, e.g. `ollama:qwen2.5:latest` | `anthropic:claude-sonnet-4-6` |
| `DATABASE_URL` | SQLAlchemy URL (SQLite or Postgres) | `sqlite:///shifa.db` |
| `CLINIC_NAME` / `APP_NAME` | Names shown to patients | `Demo Clinic` / `Shifa Desk` |
| `EMERGENCY_NUMBER` | Shown by the emergency guard | `1122` |
| `SECRET_KEY` | Signs login tokens. Set it, or everyone is logged out on each restart | random per run |
| `STAFF_PASSWORD` | Staff dashboard password. Empty disables the dashboard | empty |
| `SESSION_HOURS` | How long a login lasts | `12` |
| `DEV_SHOW_OTP` | Show the code on the login screen. **Development only** | `false` |
| `DEFAULT_COUNTRY_CODE` | Used to normalise `03xx` numbers | `+92` |
| `OTP_TTL_SECONDS`, `OTP_MAX_ATTEMPTS`, `OTP_MAX_SENDS_PER_10MIN` | OTP limits | `300`, `5`, `3` |

## HTTP API
| Method and path | Auth | Purpose |
|---|---|---|
| `POST /api/auth/request-otp` | none | Send a code to a phone number |
| `POST /api/auth/verify-otp` | none | Check the code; returns a session, or asks to register / set a name |
| `POST /api/auth/register` | registration token | Create a new patient profile |
| `POST /api/auth/set-name` | registration token | Fix a profile that has no real name |
| `POST /api/chat/stream` | patient | Send a message; reply arrives as server-sent events |
| `POST /api/appointments/book`, `/{id}/reschedule`, `/{id}/cancel`, `/{id}/confirm`; `GET /{id}/slots` | patient | The actions behind the buttons |
| `POST /api/staff/login` | none | Staff password to staff token |
| `GET /api/staff/overview` | staff | Today's appointments, handoffs, no-show metrics |
| `POST /api/staff/appointments/{id}/attendance` | staff | Mark attended or no-show |
| `POST /api/staff/handoffs/{id}/resolve` | staff | Close a handoff |

## Project layout
```
src/shifa_desk/
  api.py        FastAPI app and pages        auth.py      OTP, tokens, phone normalisation
  agent.py      prompt, agent, streaming     tools.py     6 tools the agent can call (look up, show, hand over)
  services.py   all business rules           guard.py     emergency check before the LLM
  models.py     database tables              reminders.py scheduler and reminder sender
  settings.py   .env configuration           notify.py    Notifier interface (console for now)
  web/          index.html (patient), staff.html (staff)
tests/          27 tests: services, auth, API, agent flow, guard
docs/           project-overview.html, architecture.html
```
Read `docs/architecture.html` for how the pieces fit together and why.

## Troubleshooting
- **`LLM_MODEL` ignored:** a Windows environment variable overrides `.env`. Check with `echo %LLM_MODEL%`.
- **`Unable to infer model provider`:** the value needs the prefix, e.g. `ollama:qwen2.5:latest`.
- **Slow replies on a local model:** run without `--reload`, use a 3B model such as `qwen2.5:3b`, and check `ollama ps`.
- **Greeting shows a number:** the profile has no real name; log in again and enter it once when asked.

## Before real patients
Real SMS/WhatsApp notifier, Postgres and a persistent agent memory, HTTPS, per-staff accounts, scripted evaluations
of the agent, and a stronger model than a small local one. Details are in `docs/project-overview.html`.
