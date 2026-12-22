# React frontend

The root launcher serves the build from `frontend/dist`. To edit the website, start the API on port 8000, then open a second Windows Command Prompt in this folder. Use Node.js 22.12 or newer.

```bat
npm ci
npm run dev
```

Open the URL Vite prints. It proxies /api to the local backend. Keep secrets in the backend configuration. The optional VITE_API_URL variable is public and can change the service address.

After editing, stop Vite and run the following to update the packaged site. Restart the launcher and reload the browser.

```bat
npm run lint
npm run build
```

Keep the built assets in the distribution. See [the API guide](../backend/docs/frontend-integration.md) for the data sources used by each page.
