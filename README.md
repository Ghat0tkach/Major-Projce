# AI Voice Support (Clinic Booking + Payments)

Production-style voice support backend built with FastAPI, Twilio Voice Media Streams, Sarvam STT/TTS, Groq LLM routing, booking state management, and Razorpay payment links.

This README is updated for the **current architecture** in this repo.

---

## What This System Does

- Handles incoming Twilio voice calls.
- Streams caller audio to backend over WebSocket (`/media-stream`).
- Converts audio and performs VAD.
- Runs streaming STT (Sarvam) and TTS (Sarvam).
- Routes conversation via Groq.
- Runs a dedicated booking flow with tool-style actions:
  - `check_availability`
  - `payment_link_or_resend`
  - `check_payment_status`
  - `exit_booking`
- Creates Razorpay payment links and checks payment status.
- Logs interactions to JSONL for debugging.
- Serves a clinic dashboard UI (`index.html`) from FastAPI.

---

## Current High-Level Flow

1. Caller hits Twilio number.
2. Twilio calls `POST /incoming-call`.
3. Server returns TwiML with `<Connect><Stream>` to `/media-stream`.
4. Twilio streams audio frames.
5. Backend:
   - decodes mu-law audio
   - resamples audio
   - runs VAD
   - streams speech to Sarvam STT
6. Transcript goes to conversation loop.
7. Booking flow runs first (if relevant).
8. If not in booking flow, general Groq agent routing + response generation runs.
9. TTS audio is sent back to caller via Twilio stream.

---

## Booking Agent Behavior

Booking is stateful and safety-constrained.

### Stages

- `idle`
- `collecting_details`
- `offer_pending`
- `awaiting_payment`
- `confirmed`

### Tool decisions

Booking tool selection is LLM-driven with stage/context constraints:

- `check_availability`: collect/resolve date + time and offer slot
- `payment_link_or_resend`: generate link on confirmation or help with link resend behavior
- `check_payment_status`: verify payment status from Razorpay
- `exit_booking`: explicit cancel/exit intent

### Payment behavior

- Razorpay link is generated via API.
- By default, **Razorpay SMS notify is used**.
- Optional Twilio payment-link SMS is controlled via:
  - `TWILIO_PAYMENT_LINK_SMS_ENABLED` (default `false`)

---

## Dashboard UI (Served by FastAPI)

Open:

- `http://localhost:8000/`

Capabilities:

- Edit and save `clinic.txt` from UI
- View bookings from CSV
- View recent transactions
  - Live Razorpay when available
  - Local fallback if Razorpay rate-limits
- Manual refresh button for transactions
- Auto refresh every 5 minutes

---

## API Endpoints

### Health

- `GET /health`

### Calls & Media

- `POST /incoming-call`
- `WS /media-stream`

### Webhooks

- `POST /webhooks/razorpay`

### Dashboard + Data APIs

- `GET /` -> serves `index.html`
- `GET /api/clinic-context`
- `PUT /api/clinic-context`
- `GET /api/bookings`
- `PATCH /api/bookings/{booking_id}`
- `GET /api/transactions/recent?count=10&force=false`

`/api/transactions/recent` returns:

- `source: "live"` when live Razorpay list API works
- `source: "fallback"` when it falls back to local booking-linked data

---

## Project Structure

```text
ai-voice-support/
├─ main.py
├─ config.py
├─ index.html
├─ requirements.txt
├─ .env.example
├─ data/
│  └─ bookings.csv
├─ knowledge_base/
│  └─ docs/
│     └─ clinic.txt
├─ logs/
│  └─ interactions.jsonl
├─ models/
│  ├─ events.py
│  └─ intent.py
├─ routers/
│  ├─ calls.py
│  ├─ stream.py
│  ├─ webhooks.py
│  └─ dashboard.py
├─ services/
│  ├─ audio.py
│  ├─ booking.py
│  ├─ booking_flow.py
│  ├─ interaction_log.py
│  ├─ llm.py
│  ├─ messaging.py
│  ├─ payment.py
│  ├─ session.py
│  ├─ stt.py
│  └─ tts.py
└─ utils/
   ├─ sentence_splitter.py
   └─ vad.py
```

---

## Environment Setup

```bash
cd "/Users/vikram/major project/ai-voice-support"
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Set required keys in `.env`:

- Twilio
  - `TWILIO_ACCOUNT_SID`
  - `TWILIO_AUTH_TOKEN`
  - `TWILIO_PHONE_NUMBER`
- Groq
  - `GROQ_API_KEY`
- Sarvam
  - `SARVAM_API_KEY`
- Razorpay
  - `RAZORPAY_KEY_ID`
  - `RAZORPAY_KEY_SECRET`

And set:

- `BASE_URL` to your public HTTPS URL (e.g. ngrok)

Optional:

- `TWILIO_PAYMENT_LINK_SMS_ENABLED=false` (recommended when Razorpay SMS is enough)

---

## Run

Start server:

```bash
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

If testing from Twilio via tunnel:

```bash
ngrok http 8000
```

Set Twilio Voice webhook to:

- `https://<your-public-url>/incoming-call`

---

## Debugging & Logs

### Interaction log

- File: `logs/interactions.jsonl`
- Includes events like:
  - `user_turn`
  - `assistant_booking_turn`
  - `assistant_turn`
  - `agent_decision`
  - `booking_flow_error`

### Booking/payment traces

Booking turns include:

- stage
- payment status
- payment link ids/urls
- booking trace (`tool`, `confidence`, `reason`, `action_summary`)

### Common issue: transactions blank

If Transactions page is blank:

- check browser network response for `/api/transactions/recent`
- if `source=fallback`, Razorpay likely rate-limited (`429`) and local fallback is shown
- if `source=live` with empty items, you may be on a different Razorpay account/mode than expected

---

## Important Operational Notes

- `200 OK` from your API does not always mean live provider success; inspect `source` and warnings.
- Twilio auth errors (`20003`) indicate invalid credentials for outbound message calls.
- Razorpay may rate-limit transaction listing; fallback handling is implemented.
- STT can produce noisy fragments; booking flow uses both extraction and deterministic checks.

---

## Recommended Validation Script (Manual)

One clean call sequence:

1. "Mujhe 25 tareekh shaam 6 baje booking chahiye"
2. "Haan confirm"
3. Receive Razorpay link SMS and pay
4. "Payment kar diya"

Expected stage progression:

- `collecting_details` -> `offer_pending` -> `awaiting_payment` -> `confirmed` (after payment verified)

---

## License / Usage

Internal project usage.

