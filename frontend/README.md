# PublicPrinter frontend

Start the [backend](../backend/README.md), then run these commands from `frontend`.

```sh
npm ci
npm run dev
```

Vite forwards browser requests under `/api` to the backend on port `8000`. Run `npm run dev -- --host` to open the form from another device on your LAN.

For deployment, run `npm run build` and serve `dist`. By default, route `/api/*` to FastAPI and strip the `/api` prefix. If the backend has its own public HTTPS URL, set `VITE_API_BASE_URL` to that URL before building.

The Twitch embed uses the current page hostname and defaults to `TheCatPrinter`. Set `VITE_TWITCH_CHANNEL` before building to use a different channel. Use HTTPS on a deployed hostname. The LAN development URL can be used to try the print form without the embed.
