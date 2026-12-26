# Deploy Twiggy Genie

The app is a single Python process; no database, no API keys, no external requests.

## Render (simplest)

1. Push this repo to GitHub.
2. Create a **Web Service** from `https://github.com/SyedUzairnaqvi/twiggy-genie`.
3. Runtime: **Python 3**, Build command `pip install -r requirements.txt`, Start command
   `uvicorn app.main:app --host 0.0.0.0 --port $PORT`.
4. Set `SIM_SPEED=60` if you want order-status updates to advance every couple of seconds
   during the walkthrough; omit it for real-time minutes.
5. Keep the service up until 31 Jan and submit the `/` URL as your live link.

`Procfile` and `runtime.txt` already contain those defaults for Railway / Fly.io too.

## Quick tunnel from this machine (stopgap only)

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000
cloudflared tunnel --url http://127.0.0.1:8000
```

The tunnel URL dies when the machine sleeps or the terminal closes, so prefer Render,
Railway or Fly.io for the actual submission.

## Verify after deploying

- `GET /` -> 200 (Genie chat page)
- `GET /health` -> `{"status":"ok"}`
- `POST /api/eval/token` with `{"diet":"veg","city":"Bengaluru","budget":400}` -> 200
- `POST /mcp` `initialize` -> 200 with `mcp-session-id`
